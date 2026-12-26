from __future__ import annotations

import contextlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.admin.service import AdminService, InvalidManagement
from dark_factory.catalog.roles import RoleNotFound
from dark_factory.domain.models import (
    Agent,
    Message,
    MessageKind,
    Spec,
    SpecStatus,
    Task,
    TaskStatus,
    worktree_name,
)
from dark_factory.domain.states import InvalidTransition
from dark_factory.git_svc.integration import Author, Checker, Integration, IntegrationResult
from dark_factory.git_svc.worktrees import GitError, Worktrees
from dark_factory.host_svc.base import InvalidIssue, issue_number
from dark_factory.knowledge.tools import KnowledgeTools
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.idle import has_open_task, protected
from dark_factory.prompting.compose import builtin_skills
from dark_factory.quality.checks import ChecksResult, ChecksRunner, isolation_of
from dark_factory.store.factory_store import MEMORY_SECTIONS, FactoryStore, NotFound, now
from dark_factory.telemetry.timeline import publish_commits

SYNC = "sync"
MERGE_CHECKS = "merge_checks"
QA_SMOKE = "qa_smoke"
SECTION_BY_NAME = dict(zip(("project", "preferences", "learnings", "errors"), MEMORY_SECTIONS, strict=True))
"""Short name (used by the tool) → section title in MEMORY.md."""


class Mail(Protocol):
    def deliver(self, message: Message) -> None: ...


class SpecFlowPort(Protocol):
    async def after_task_change(self, spec_id: str) -> None: ...
    async def after_pr_review(self, spec_id: str, approved: bool, comments: str) -> None: ...
    async def after_qa(self, spec_id: str, approved: bool, reasons: list[str], qa: str) -> list[str]: ...
    async def after_owner_decision(self, spec_id: str, approved: bool, reasons: list[str]) -> list[str]: ...
    async def check_host(self) -> None: ...


class Refusal(ToolError):
    """Reason returned to the LLM when a tool cannot run."""


def _author(p: Agent) -> Author:
    return Author(f"{p.name} (Dark Factory)", f"{p.uuid}@dark-factory.local")


class FactoryTools:
    """Business rules of the factory MCP tools. Each method takes the calling agent (resolved from the session
    token) and returns a text for the LLM."""

    def __init__(
        self,
        store: FactoryStore,
        worktrees: Worktrees,
        integration: Integration,
        mail: Mail,
        flow: SpecFlowPort,
        events: EventBus,
        checks: ChecksRunner | None = None,
        close_session: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.store = store
        self.close_session = close_session
        self.worktrees = worktrees
        self.integration = integration
        self.mail = mail
        self.flow = flow
        self.events = events
        self.checks = checks or ChecksRunner(store.runtime, events, isolation_of(store))
        self.admin = AdminService(store)
        self.knowledge = KnowledgeTools(store, events)

    # ---------- helpers ----------
    def _agent(self, ref: str) -> Agent:
        target = ref.strip().lower()
        for p in self.store.list_agents():
            if target in (p.uuid.lower(), p.name.lower()):
                return p
        raise Refusal(f"Agent '{ref}' does not exist.")

    def _subtree(self, manager: Agent) -> set[str]:
        all_items = self.store.list_agents()
        findings: set[str] = set()
        boundary = [manager.uuid]
        while boundary:
            current = boundary.pop()
            for p in all_items:
                if p.manager == current and p.uuid not in findings:
                    findings.add(p.uuid)
                    boundary.append(p.uuid)
        return findings

    def _spec(self, spec_id: str) -> Spec:
        try:
            return self.store.get_spec(spec_id)
        except NotFound as exc:
            raise Refusal(f"Spec {spec_id} does not exist.") from exc

    def _task(self, spec_id: str, task_id: str) -> Task:
        try:
            return self.store.get_task(spec_id, task_id)
        except NotFound as exc:
            raise Refusal(f"Task {task_id} does not exist in {spec_id}.") from exc

    def _send(
        self,
        sender: Agent,
        recipient: Agent,
        kind: MessageKind,
        text: str,
        spec: str | None = None,
        task: str | None = None,
        urgent: bool = False,
    ) -> None:
        msg = Message(
            id=str(uuid.uuid4()),
            sender=sender.uuid,
            recipient=recipient.uuid,
            kind=kind,
            text=text,
            created_at=now(),
            urgent=urgent,
            spec=spec,
            task=task,
        )
        self.mail.deliver(msg)

    def _save_task(self, task: Task, commit_message: str, action: str | None = None, **details: str) -> None:
        """Saves, commits and publishes. `action` (created, started, completed, returned, integrated...) feeds the
        spec timeline and the metrics."""
        try:
            self.store.save_task(task)
        except InvalidTransition as exc:
            raise Refusal(str(exc)) from exc
        self.store.commit(commit_message)
        self.events.publish(
            "task",
            spec=task.spec,
            task=task.id,
            status=task.status.value,
            action=action,
            assignee=task.assignee,
            title=task.title,
            **details,
        )

    # ---------- team ----------
    def get_my_team(self, ch: Agent) -> str:
        manager = self.store.get_agent(ch.manager) if ch.manager else None
        lines = [
            f"You: {ch.name} ({ch.title})",
            f"Manager: {manager.name} ({manager.title})" if manager else "Manager: none",
        ]
        subs = self.admin.reports(ch.uuid)
        lines.append("Reports:" + ("" if subs else " none"))
        for s in subs:
            lines.append(
                f"- {s.name} ({s.title}, {s.provider.value}/{s.model}) · skills: {', '.join(s.skills) or '—'} "
                f"· MCPs: {', '.join(s.mcps) or '—'}"
            )
        pairs = [p for p in self.store.list_agents() if p.manager == ch.manager and p.uuid != ch.uuid and ch.manager]
        if pairs:
            lines.append("Peers: " + ", ".join(f"{p.name} ({p.title})" for p in pairs))
        if subs:
            factory = self.store.load_factory()
            lines.append(
                "Factory catalog for assign_skills · MCPs: "
                f"{', '.join(sorted(factory.available_mcps)) or '— (none configured)'} · skills: "
                f"{', '.join(factory.available_skills) or 'any'}"
            )
        return "\n".join(lines)

    def get_spec(self, ch: Agent, spec_id: str) -> str:
        spec = self._spec(spec_id)
        tasks = self.store.list_tasks(spec.id)
        lines = [f"{spec.id} — {spec.title} [{spec.status.value}]", spec.body.strip(), "", "Tasks:"]
        for t in tasks:
            resp = self.store.get_agent(t.assignee).name if t.assignee else "unassigned"
            extra = " (awaiting review)" if t.awaiting_review else ""
            lines.append(f"- {t.id} [{t.status.value}{extra}] {t.title} — {resp}")
        return "\n".join(lines)

    def get_task(self, ch: Agent, spec_id: str, task_id: str) -> str:
        t = self._task(spec_id, task_id)
        return f"{t.id} [{t.status.value}] {t.title}\nAssignee: {t.assignee}\nReviewer: {t.reviewer}\n\n{t.body}"

    # ---------- specs and tasks ----------
    def create_spec(
        self,
        ch: Agent,
        title: str,
        request: str,
        goal: str,
        definition_of_done: str,
        issue: str | None = None,
    ) -> str:
        if ch.manager and not self.admin.reports(ch.uuid):
            raise Refusal("Only the Supervisor or an agent with reports can create specs.")
        try:
            number = issue_number(issue)
        except InvalidIssue as exc:
            raise Refusal(str(exc)) from exc
        spec_id = self.store.next_spec_id()
        body = f"## Request\n{request}\n\n## Goal\n{goal}\n\n## Definition of done\n{definition_of_done}\n"
        factory = self.store.load_factory()
        spec = Spec(
            id=spec_id,
            title=title,
            status=SpecStatus.IN_PROGRESS,
            supervisor=factory.supervisor,
            owner=ch.uuid,
            created_at=now(),
            folder=FactoryStore.folder_for_spec(spec_id, title),
            body=body,
            issue=number,
        )
        self.store.save_spec(spec)
        self.store.commit(f"{spec_id}: create spec '{title}'")
        self.events.publish("spec", spec=spec_id, status=spec.status.value)
        return f"Spec {spec_id} created. Now create its tasks with create_task."

    def create_task(
        self,
        ch: Agent,
        spec_id: str,
        title: str,
        description: str,
        definition_of_done: str,
        assignee: str | None = None,
        depends_on: list[str] | None = None,
    ) -> str:
        spec = self._spec(spec_id)
        if not self.admin.reports(ch.uuid):
            raise Refusal("Only an agent with reports can create tasks.")
        resp = self._agent(assignee) if assignee else None
        if resp and resp.uuid not in self._subtree(ch):
            raise Refusal(f"{resp.name} is not below you in the hierarchy.")
        task = Task(
            id=self.store.next_task_id(spec.id),
            spec=spec.id,
            title=title,
            status=TaskStatus.TODO,
            assignee=resp.uuid if resp else None,
            reviewer=resp.manager if resp else None,
            created_by=ch.uuid,
            depends_on=tuple(depends_on or ()),
            body=f"## Description\n{description}\n\n## Definition of done\n{definition_of_done}\n\n## History\n",
        )
        self._save_task(task, f"{spec.id}/{task.id}: create task '{title}'", "created")
        return f"Task {task.id} created in todo/."

    def assign_task(
        self, ch: Agent, recipient: str, text: str, spec_id: str | None = None, task_id: str | None = None
    ) -> str:
        destination = self._agent(recipient)
        if destination.manager != ch.uuid:
            raise Refusal(f"{destination.name} is not your direct report.")
        if task_id:
            if not spec_id:
                raise Refusal("Pass spec_id together with task_id.")
            t = self._task(spec_id, task_id)
            self._save_task(
                replace(t, assignee=destination.uuid, reviewer=ch.uuid),
                f"{spec_id}/{task_id}: assigned to {destination.name}",
            )
        self._send(ch, destination, MessageKind.ASSIGNMENT, text, spec=spec_id, task=task_id)
        return f"Assigned to {destination.name}."

    def send_message(self, ch: Agent, recipient: str, text: str, urgent: bool = False) -> str:
        destination = self._agent(recipient)
        allowed = (
            destination.manager == ch.uuid
            or ch.manager == destination.uuid
            or (ch.manager and destination.manager == ch.manager)
        )
        if not allowed:
            raise Refusal(
                "You can only message your manager, your direct reports and peers with the same manager; "
                f"{destination.name} is none of them."
            )
        self._send(ch, destination, MessageKind.MESSAGE, text, urgent=urgent)
        return f"Message sent to {destination.name}."

    async def start_task(self, ch: Agent, spec_id: str, task_id: str, existing_work: str | None = None) -> str:
        if existing_work not in (None, "keep", "discard"):
            raise Refusal("existing_work must be 'keep' or 'discard'.")
        t = self._task(spec_id, task_id)
        if t.assignee != ch.uuid:
            raise Refusal(f"{task_id} is not yours.")
        if t.system == SYNC:
            raise Refusal(f"{task_id} is the sync with the base branch: resolve the conflicts and call finish_sync.")
        if await self.worktrees.rebase_in_progress(spec_id):
            raise Refusal(f"{spec_id} is syncing with the base branch; wait for the Supervisor to finish.")
        resuming = t.status is TaskStatus.DOING
        if t.status is TaskStatus.TODO and existing_work is None:
            pending = await self.integration.pending_work(spec_id, _worktree_name(ch))
            if pending:
                folder = self.worktrees.folder(spec_id, _worktree_name(ch))
                items_list = "\n".join(f"- {x}" for x in pending[:20])
                raise Refusal(
                    f"Your worktree {folder} has work that was not integrated yet:\n{items_list}\n\n"
                    "Nothing was deleted. Call start_task again with existing_work='keep' to use that work in this "
                    "task, or 'discard' to start over from the current integration. Next time, call start_task "
                    "before editing files."
                )
        if t.status is TaskStatus.TODO:
            self._save_task(
                replace(t, status=TaskStatus.DOING), f"{spec_id}/{task_id}: started by {ch.name}", "started"
            )
        elif not resuming:
            raise Refusal(f"{task_id} is {t.status.value}.")
        base = self.store.load_factory().base_branch
        # returned or resumed task: the work already in the worktree stays
        keep = resuming or existing_work == "keep"
        folder = await self.integration.prepare_executor(spec_id, base, _worktree_name(ch), keep=keep)
        await self.flow.after_task_change(spec_id)
        branch = self.worktrees.branch(spec_id, _worktree_name(ch))
        return f"Task {task_id} in progress. Work in: {folder} (branch {branch})."

    async def report_done(self, ch: Agent, spec_id: str, task_id: str, summary: str) -> str:
        t = self._task(spec_id, task_id)
        if t.assignee != ch.uuid or t.status is not TaskStatus.DOING:
            raise Refusal(f"{task_id} is not in progress with you.")
        if t.system == SYNC:
            raise Refusal(f"{task_id} ends with finish_sync, not report_done.")
        if not t.reviewer:
            raise Refusal(f"{task_id} has no reviewer (you have no manager).")
        body = t.body.rstrip() + f"\n- {now():%Y-%m-%d %H:%M} {ch.name} finished: {summary}\n"
        self._save_task(
            replace(t, awaiting_review=True, body=body),
            f"{spec_id}/{task_id}: finished by {ch.name}, awaiting review",
            "completed",
        )
        reviewer = self.store.get_agent(t.reviewer)
        branch = self.worktrees.branch(spec_id, _worktree_name(ch))
        text = (
            f"{ch.name} finished {task_id} ({t.title}): {summary}\n"
            f"Review it with task_diff (branch {branch}) and call integrate_task or return_task."
        )
        self._send(ch, reviewer, MessageKind.COMPLETION, text, spec=spec_id, task=task_id)
        # after notifying the reviewer: a git read problem must not leave the task waiting on someone unaware of it
        if attempt := await self.integration.attempt(spec_id, _worktree_name(ch)):
            publish_commits(self.events, spec_id, "attempt", [replace(attempt, task=task_id)], task=task_id)
        return f"Completion reported to {reviewer.name}."

    async def task_diff(self, ch: Agent, spec_id: str, task_id: str) -> str:
        t = self._task(spec_id, task_id)
        if ch.uuid not in (t.reviewer, t.assignee) or not t.assignee:
            raise Refusal(f"Only the assignee and the reviewer of {task_id} see its diff.")
        name = _worktree_name(self.store.get_agent(t.assignee))
        diff = await self.integration.task_diff(spec_id, name)
        pending = [p for p in await self.integration.pending_work(spec_id, name) if p.startswith("uncommitted:")]
        notice = f"\n\nNot committed (not part of the diff): {'; '.join(pending)}" if pending else ""
        return (diff or f"{task_id}: the assignee's branch adds nothing to the spec branch.") + notice

    def return_task(self, ch: Agent, spec_id: str, task_id: str, reason: str) -> str:
        t = self._task(spec_id, task_id)
        if t.reviewer != ch.uuid or not t.awaiting_review:
            raise Refusal(f"{task_id} is not awaiting your review.")
        self._save_task(
            replace(t, awaiting_review=False),
            f"{spec_id}/{task_id}: returned by {ch.name}",
            "returned",
            by=ch.uuid,
            reason=reason,
        )
        assert t.assignee
        self._send(
            ch,
            self.store.get_agent(t.assignee),
            MessageKind.MESSAGE,
            f"{task_id} returned: {reason}",
            spec=spec_id,
            task=task_id,
        )
        return "Task returned."

    async def block_task(self, ch: Agent, spec_id: str, task_id: str, reason: str) -> str:
        t = self._task(spec_id, task_id)
        if t.assignee != ch.uuid:
            raise Refusal(f"{task_id} is not yours.")
        self._save_task(
            replace(t, status=TaskStatus.BLOCKED, blocker=reason),
            f"{spec_id}/{task_id}: blocked ({reason})",
            "blocked",
            reason=reason,
        )
        if ch.manager:
            self._send(
                ch,
                self.store.get_agent(ch.manager),
                MessageKind.MESSAGE,
                f"{task_id} blocked: {reason}",
                spec=spec_id,
                task=task_id,
            )
        await self.flow.after_task_change(spec_id)
        return "Task blocked; your manager was notified."

    async def unblock_task(self, ch: Agent, spec_id: str, task_id: str) -> str:
        t = self._task(spec_id, task_id)
        if t.reviewer != ch.uuid:
            raise Refusal(f"Only the manager of {task_id}'s assignee can unblock it.")
        self._save_task(replace(t, status=TaskStatus.DOING, blocker=None), f"{spec_id}/{task_id}: unblocked")
        if t.assignee:
            self._send(
                ch,
                self.store.get_agent(t.assignee),
                MessageKind.MESSAGE,
                f"{task_id} unblocked; you can go on.",
                spec=spec_id,
                task=task_id,
            )
        await self.flow.after_task_change(spec_id)
        return "Task unblocked."

    async def integrate_task(self, ch: Agent, spec_id: str, task_id: str, without_changes: bool = False) -> str:
        t = self._task(spec_id, task_id)
        if t.system == SYNC:
            raise Refusal(f"{task_id} ends with finish_sync.")
        if t.reviewer != ch.uuid or not t.awaiting_review or not t.assignee:
            raise Refusal(f"{task_id} is not awaiting your review.")
        executor = self.store.get_agent(t.assignee)
        if without_changes:
            return await self._complete_without_changes(ch, t, executor)
        try:
            r = await self.integration.integrate_task(
                spec_id, t.id, t.title, _worktree_name(executor), _author(ch), self._checker(spec_id, t.id)
            )
        except GitError as exc:
            if str(exc) == f"{task_id}: no changes to integrate":
                raise Refusal(
                    f"{task_id} has no changes to integrate. If the task needs no repository change (knowledge, "
                    "analysis, a decision), call integrate_task with without_changes=true; otherwise return_task."
                ) from exc
            raise Refusal(str(exc)) from exc
        return await self._after_integration(ch, t, executor, r)

    async def _complete_without_changes(self, ch: Agent, t: Task, executor: Agent) -> str:
        """A task whose work is not in the repository (a knowledge map, an analysis): done without a commit, but
        only when the assignee's worktree really has nothing that would be lost."""
        if pending := await self.integration.pending_work(t.spec, _worktree_name(executor)):
            raise Refusal(f"{t.id} has repository changes ({'; '.join(pending)}): integrate it without the flag.")
        completed = replace(t, status=TaskStatus.DONE, commit=None, awaiting_review=False, without_changes=True)
        self._save_task(completed, f"{t.spec}/{t.id}: done without repository changes", "integrated", by=ch.uuid)
        self.store.append_history(executor.uuid, f"{now():%Y-%m-%d} · {t.spec} {t.id} {t.title} · ✓ · no commit")
        self.store.commit(f"{executor.name}: history {t.id}")
        self._send(
            ch,
            executor,
            MessageKind.SYSTEM,
            f"{t.id} accepted without repository changes. Thanks!",
            spec=t.spec,
            task=t.id,
        )
        await self.flow.after_task_change(t.spec)
        return f"{t.id} done without repository changes."

    async def finish_integration(self, ch: Agent, spec_id: str, task_id: str) -> str:
        t = self._task(spec_id, task_id)
        if t.reviewer != ch.uuid or not t.assignee:
            raise Refusal(f"{task_id} is not reviewed by you.")
        try:
            r = await self.integration.finish_integration(
                spec_id, t.id, t.title, _author(ch), self._checker(spec_id, t.id)
            )
        except GitError as exc:
            raise Refusal(str(exc)) from exc
        return await self._after_integration(ch, t, self.store.get_agent(t.assignee), r)

    def _checker(self, spec_id: str, task_id: str) -> Checker | None:
        checks = self.store.load_committed_factory().checks
        if checks is None or not checks.integration:
            return None

        async def check(folder: Path) -> ChecksResult:
            return await self.checks.run(checks, folder, spec_id, f"integration-{task_id}", task_id)

        return check

    def _return_for_checks(self, ch: Agent, t: Task, executor: Agent, checks: ChecksResult) -> str:
        body = t.body.rstrip() + f"\n- {now():%Y-%m-%d %H:%M} integration checks failed ({checks.log.name})\n"
        self._save_task(
            replace(t, awaiting_review=False, body=body),
            f"{t.spec}/{t.id}: returned by the integration checks",
            "returned",
            by="checks",
            reason="integration checks failed",
        )
        self._send(
            ch,
            executor,
            MessageKind.SYSTEM,
            f"{t.id} came back to you: the integration checks failed with your change merged into the spec branch. "
            f"Fix it in your worktree {self.worktrees.folder(t.spec, _worktree_name(executor))}, run the checks and "
            f"report again with report_done.\n\n"
            f"{checks.summary()}",
            spec=t.spec,
            task=t.id,
        )
        return f"Integration checks failed; {t.id} returned to {executor.name} with the output. Nothing was integrated."

    async def _after_integration(self, ch: Agent, t: Task, executor: Agent, r: IntegrationResult) -> str:
        if r.checks is not None and not r.checks.ok:
            return self._return_for_checks(ch, t, executor, r.checks)
        if not r.ok:
            folder = self.worktrees.folder(t.spec, "integration")
            return (
                f"Conflict integrating {t.id}: {', '.join(r.conflicts)}. Resolve it in {folder}, run the tests, "
                "git add the files and call finish_integration. Save what you learned."
            )
        completed = replace(t, status=TaskStatus.DONE, commit=r.commit, awaiting_review=False)
        self._save_task(completed, f"{t.spec}/{t.id}: integrated ({(r.commit or '')[:8]})", "integrated", by=ch.uuid)
        if r.commit:
            with contextlib.suppress(Exception):
                publish_commits(
                    self.events, t.spec, "integrated", [await self.integration.describe(t.spec, r.commit)], task=t.id
                )
        self.store.append_history(
            executor.uuid, f"{now():%Y-%m-%d} · {t.spec} {t.id} {t.title} · ✓ · commit {(r.commit or '')[:8]}"
        )
        self.store.commit(f"{executor.name}: history {t.id}")
        self._send(
            ch,
            executor,
            MessageKind.SYSTEM,
            f"{t.id} integrated in commit {(r.commit or '')[:8]}. Thanks!",
            spec=t.spec,
            task=t.id,
        )
        await self.flow.after_task_change(t.spec)
        return f"{t.id} integrated: commit {r.commit}."

    async def finish_sync(self, ch: Agent, spec_id: str) -> str:
        """Continues rebasing the integration onto the base branch once the manager resolved the conflicts (git add)."""
        open_items = [t for t in self.store.list_tasks(spec_id) if t.system == SYNC and t.status is TaskStatus.DOING]
        if not open_items:
            raise Refusal(f"{spec_id} has no open sync with the base branch.")
        t = open_items[0]
        if t.assignee != ch.uuid:
            raise Refusal(f"The sync of {spec_id} belongs to another agent.")
        try:
            r = await self.integration.continue_sync(spec_id)
        except GitError as exc:
            raise Refusal(str(exc)) from exc
        folder = self.worktrees.folder(spec_id, "integration")
        if not r.ok:
            return (
                f"There are still conflicts in {folder}: {', '.join(r.conflicts)}. Resolve them, run the tests, "
                "git add the files and call finish_sync again."
            )
        completed = replace(t, status=TaskStatus.DONE, commit=r.head)
        self._save_task(completed, f"{spec_id}/{t.id}: synced with the base branch ({(r.head or '')[:8]})")
        with contextlib.suppress(Exception):  # history record: must not break the completion
            publish_commits(self.events, spec_id, "synced", await self.integration.registered_items(spec_id))
        await self.flow.after_task_change(spec_id)
        return f"{spec_id} synced with the base branch (HEAD {(r.head or '')[:8]}). The PR goes on automatically."

    # ---------- agents ----------
    def hire_agent(
        self,
        ch: Agent,
        name: str,
        title: str,
        provider: str,
        model: str,
        role: str,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        context_window_max: int = 120_000,
        about: str = "",
    ) -> str:
        if not ch.can_hire:
            raise Refusal("You do not have permission to hire agents.")
        if len(self.admin.reports(ch.uuid)) >= ch.max_reports:
            raise Refusal(f"You already have the maximum of {ch.max_reports} reports.")
        try:
            new = self.admin.hire_agent(
                created_by=ch.uuid,
                name=name,
                title=title,
                provider=provider,
                model=model,
                role=role,
                manager=ch.uuid,
                skills=skills or [],
                mcps=mcps or [],
                context_window_max=context_window_max,
                about=about,
            )
        except (InvalidManagement, RoleNotFound, ValueError) as exc:
            raise Refusal(f"Could not hire: {exc}") from exc
        self.events.publish("agent", agent=new.uuid, action="created", by=ch.uuid)
        return f"{new.name} hired ({new.uuid}), reporting to you."

    def assign_skills(
        self,
        ch: Agent,
        recipient: str,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        mode: str = "add",
    ) -> str:
        """Manager adjusts the skills and MCPs of someone below them in the hierarchy."""
        destination = self._agent(recipient)
        if destination.uuid not in self._subtree(ch):
            raise Refusal(f"{destination.name} is not below you in the hierarchy.")
        if mode not in ("add", "remove", "replace"):
            raise Refusal("mode must be 'add', 'remove' or 'replace'.")
        factory = self.store.load_factory()
        requested_mcps, requested_skills = list(mcps or []), list(skills or [])
        if factory.available_mcps and mode != "remove":
            unknown = [m for m in requested_mcps if m not in factory.available_mcps]
            if unknown:
                raise Refusal(
                    f"MCPs not in the factory catalog: {', '.join(unknown)}. "
                    f"Available: {', '.join(sorted(factory.available_mcps))}."
                )
        if factory.available_skills and mode != "remove":
            builtin = builtin_skills()
            unknown_items = [k for k in requested_skills if k not in factory.available_skills and k not in builtin]
            if unknown_items:
                raise Refusal(
                    f"Skills not in the factory catalog: {', '.join(unknown_items)}. "
                    f"Available: {', '.join(factory.available_skills)}."
                )

        def apply(current: tuple[str, ...], requested: list[str], given: bool) -> list[str]:
            if not given:
                return list(current)
            if mode == "replace":
                return list(dict.fromkeys(requested))
            if mode == "remove":
                return [x for x in current if x not in requested]
            return list(dict.fromkeys([*current, *requested]))

        new_skills = apply(destination.skills, requested_skills, skills is not None)
        new_mcps = apply(destination.mcps, requested_mcps, mcps is not None)
        updated = self.admin.edit_agent(destination.uuid, skills=new_skills, mcps=new_mcps)
        self.events.publish("agent", agent=destination.uuid, action="skills", by=ch.uuid)
        summary = f"skills: {', '.join(updated.skills) or '—'} · MCPs: {', '.join(updated.mcps) or '—'}"
        self._send(
            ch,
            destination,
            MessageKind.MESSAGE,
            f"{ch.name} adjusted your skills ({summary}). New MCPs are available from your next session on.",
        )
        return f"{updated.name} now has {summary}."

    # ---------- knowledge ----------
    def save_learning(self, ch: Agent, text: str, general: bool = False, section: str = "learnings") -> str:
        if section not in SECTION_BY_NAME:
            raise Refusal(f"section must be one of: {', '.join(SECTION_BY_NAME)}.")
        self.store.append_memory(ch.uuid, text, SECTION_BY_NAME[section])
        if general:
            self.store.promote_knowledge(text.split(".")[0][:60], text, ch.name)
        self.store.commit(f"{ch.name}: learning")
        return "Learning saved" + (" and promoted to the knowledge base (knowledge/notes)." if general else ".")

    def write_note(self, ch: Agent, title: str, text: str, spec_id: str | None = None) -> str:
        path = self.store.write_note(title, f"{text}\n\n— {ch.name}", spec=spec_id)
        self.store.commit(f"note: {title}")
        return f"Note created: {path.name}"

    def write_adr(self, ch: Agent, title: str, context: str, decision: str, consequences: str) -> str:
        path = self.store.write_adr(title, context, decision, consequences)
        self.store.commit(f"adr: {title}")
        return f"ADR created: {path.name}"

    def rewrite_memory(self, ch: Agent, text: str) -> str:
        """The agent replaces their own memory with the consolidated version (the four sections are kept)."""
        if len(text.strip()) < 20:
            raise Refusal("The consolidated memory is empty: send the whole text, with the four sections.")
        lines = self.store.rewrite_memory(ch.uuid, text)
        self.store.commit(f"{ch.name}: memory consolidated ({lines} lines)")
        return f"Memory consolidated: {lines} lines."

    async def dismiss_agent(self, ch: Agent, agent: str, reason: str) -> str:
        """Manager dismisses someone below them with no open task: disables them (memory and files stay)."""
        destination = self._agent(agent)
        if destination.uuid not in self._subtree(ch):
            raise Refusal(f"{destination.name} is not below you in the hierarchy.")
        if destination.uuid in protected(self.store.load_factory()):
            raise Refusal(f"{destination.name} is the factory's Supervisor, reviewer or QA and cannot be dismissed.")
        if has_open_task(self.store, destination.uuid):
            raise Refusal(f"{destination.name} has an open task: reassign or finish it before dismissing.")
        if not reason.strip():
            raise Refusal("Give the reason for the dismissal.")
        self.store.save_agent(replace(destination, active=False))
        if self.close_session:
            await self.close_session(destination.uuid)
        self.store.commit(f"{ch.name}: dismiss {destination.name} ({reason.strip()})")
        self.events.publish("agent", agent=destination.uuid, action="dismissed", by=ch.uuid, reason=reason.strip())
        return f"{destination.name} dismissed. Their memory and files stay; the owner can re-enable them."

    def set_personality(self, ch: Agent, recipient: str, personality: str) -> str:
        """Manager sets the tone, values, style and collaboration of someone below them, from their next session."""
        destination = self._agent(recipient)
        if destination.uuid not in self._subtree(ch):
            raise Refusal(f"{destination.name} is not below you in the hierarchy.")
        self.admin.edit_agent(destination.uuid, personality=personality)
        self.events.publish("agent", agent=destination.uuid, action="personality")
        return f"{destination.name}'s personality updated; it applies from their next session."

    def save_handoff(self, ch: Agent, text: str) -> str:
        destination = self.store.runtime / "sessions" / ch.uuid / "handoff.md"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
        self.events.publish("handoff", agent=ch.uuid)
        return "Handoff saved."

    # ---------- PR ----------
    async def review_pr(self, ch: Agent, spec_id: str, decision: str, comments: str) -> str:
        factory = self.store.load_factory()
        if ch.uuid != factory.reviewer:
            raise Refusal("Only the factory's reviewer reviews PRs.")
        spec = self._spec(spec_id)
        if spec.status is not SpecStatus.IN_REVIEW:
            raise Refusal(f"{spec_id} is not in review (status {spec.status.value}).")
        if decision not in ("approve", "request_changes"):
            raise Refusal("decision must be 'approve' or 'request_changes'.")
        self.events.publish("review", spec=spec_id, decision=decision, reviewer=ch.uuid, comments=comments)
        try:
            await self.flow.after_pr_review(spec_id, decision == "approve", comments)
        except InvalidTransition as exc:
            raise Refusal(str(exc)) from exc
        return "Review recorded."

    # ---------- QA ----------
    def _spec_in_qa(self, ch: Agent, spec_id: str) -> None:
        if ch.uuid != self.store.load_factory().qa:
            raise Refusal("Only the factory's QA agent decides QA.")
        spec = self._spec(spec_id)
        if spec.status is not SpecStatus.IN_QA:
            raise Refusal(f"{spec_id} is not in QA (status {spec.status.value}).")

    async def qa_approve(self, ch: Agent, spec_id: str, remark: str = "") -> str:
        self._spec_in_qa(ch, spec_id)
        self.events.publish("qa", spec=spec_id, decision="approve", qa=ch.uuid, remark=remark)
        try:
            await self.flow.after_qa(spec_id, True, [], ch.uuid)
        except InvalidTransition as exc:
            raise Refusal(str(exc)) from exc
        return "QA approved; the PR goes on."

    async def qa_reject(self, ch: Agent, spec_id: str, reasons: list[str]) -> str:
        self._spec_in_qa(ch, spec_id)
        reasons = [m.strip() for m in reasons if m.strip()]
        if not reasons:
            raise Refusal("Rejecting needs at least one reason (one per problem).")
        self.events.publish("qa", spec=spec_id, decision="reject", qa=ch.uuid, reasons=reasons)
        try:
            created_items = await self.flow.after_qa(spec_id, False, reasons, ch.uuid)
        except InvalidTransition as exc:
            raise Refusal(str(exc)) from exc
        return f"QA rejected; fix tasks: {', '.join(created_items) or '—'}."


def _worktree_name(p: Agent) -> str:
    return worktree_name(p)
