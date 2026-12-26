from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from dataclasses import replace

from dark_factory.domain.models import Checks, Message, MessageKind, Spec, SpecStatus, Task, TaskStatus
from dark_factory.domain.states import InvalidTransition, status_from_spec, validate_spec_transition
from dark_factory.git_svc.integration import Integration
from dark_factory.git_svc.worktrees import GitError, Worktrees, git
from dark_factory.host_svc.base import HostError, HostPR, PullRequestDraft
from dark_factory.knowledge.graph import Knowledge
from dark_factory.knowledge.history import Delivery, record_delivery, spec_goal
from dark_factory.knowledge.lint import check
from dark_factory.mcp_server.tools import MERGE_CHECKS, QA_SMOKE, SYNC, Mail
from dark_factory.orchestrator.events import EventBus
from dark_factory.quality.checks import ChecksRunner, isolation_of
from dark_factory.store.factory_store import FactoryStore, now
from dark_factory.telemetry.timeline import publish_commits, spec_milestones

log = logging.getLogger(__name__)

SENDER = "dark_factory"


class InvalidDecision(ValueError):
    """The owner's decision does not apply now (approval mode, spec status or missing reason)."""


class SpecFlow:
    """Automatic spec transitions: tasks → tasks done → PR → agent review → merge → cleanup."""

    def __init__(
        self,
        store: FactoryStore,
        worktrees: Worktrees,
        host: HostPR,
        mail: Mail,
        events: EventBus,
        integration: Integration | None = None,
        checks: ChecksRunner | None = None,
    ):
        self.store = store
        self.worktrees = worktrees
        self.integration = integration or Integration(worktrees)
        self.checks = checks or ChecksRunner(store.runtime, events, isolation_of(store))
        self.host = host
        self.mail = mail
        self.events = events
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _lock(self, spec_id: str) -> asyncio.Lock:
        """One lock per spec, whatever the case of the id (the host and events may bring lowercase)."""
        return self._locks[spec_id.upper()]

    async def after_task_change(self, spec_id: str) -> None:
        async with self._lock(spec_id):
            spec = self.store.get_spec(spec_id)
            new_one = status_from_spec(spec.status, self.store.list_tasks(spec_id))
            if new_one is not spec.status:
                spec = self._change(spec, new_one)
            if spec.status is SpecStatus.TASKS_DONE:
                await self._prepare_pr(spec)

    async def after_pr_review(self, spec_id: str, approved: bool, comments: str) -> None:
        async with self._lock(spec_id):
            spec = self._no_status(spec_id, SpecStatus.IN_REVIEW)
            await self.host.record_review(spec.pr, approved, comments)
            if approved:
                spec = self._change(spec, SpecStatus.APPROVED)
                mode = self.store.load_committed_factory().approval
                if mode == "auto":
                    await self._merge(spec)
                    return
                self._change(spec, SpecStatus.AWAITING_OWNER)
                where = (
                    "they merge it on the host; the factory moves on when it notices"
                    if mode == "host"
                    else "they approve or reject it in the UI, the CLI or over MCP"
                )
                self._notify(
                    spec.supervisor,
                    spec,
                    f"The reviewer approved the PR of {spec.id}; waiting for the owner ({where}).",
                )
                return
            spec = self._change(self._change(spec, SpecStatus.CHANGES_REQUESTED), SpecStatus.IN_PROGRESS)
            self._notify(
                spec.owner or spec.supervisor,
                spec,
                f"The reviewer requested changes on the PR of {spec.id}:\n\n{comments}\n\n"
                "Create the fix tasks (create_task) and assign them. When they are all done, the PR is updated.",
            )

    async def after_owner_decision(self, spec_id: str, approved: bool, reasons: list[str]) -> list[str]:
        """`owner` mode: approved, merge; rejected, each reason becomes a task and the spec goes back to in_progress."""
        reasons = [m.strip() for m in reasons if m.strip()]
        async with self._lock(spec_id):
            spec = self.store.get_spec(spec_id)
            if self.store.load_committed_factory().approval != "owner":
                raise InvalidDecision("the factory is not in 'owner' approval mode")
            if spec.status is not SpecStatus.AWAITING_OWNER:
                raise InvalidDecision(f"{spec_id} is not awaiting the owner (status {spec.status.value})")
            if not approved and not reasons:
                raise InvalidDecision("rejecting requires at least one reason")
            self.events.publish("approval", spec=spec_id, decision="approve" if approved else "reject", reasons=reasons)
            if approved:
                await self._merge(spec)
                return []
            created_items = [self._fix_task(spec, m, "owner", "Owner") for m in reasons]
            spec = self._change(self._change(spec, SpecStatus.CHANGES_REQUESTED), SpecStatus.IN_PROGRESS)
            items_list = "\n".join(f"- {t}: {m}" for t, m in zip(created_items, reasons, strict=True))
            self._notify(
                spec.owner or spec.supervisor,
                spec,
                f"The owner rejected {spec.id}. Fix tasks created, unassigned:\n{items_list}\n\n"
                "Assign each one. When they are all integrated, the PR is updated and goes back to review.",
            )
            return created_items

    async def check_host(self) -> None:
        """Run by the watchdog. Moves on the specs waiting for something outside the factory: the PR the owner merged
        or closed on the host (`host` mode), the merge a host policy held back and the automatic merge that failed on
        a git or host error (retried while there is no open system task)."""
        mode = self.store.load_committed_factory().approval
        for summary in self.store.list_specs():
            async with self._lock(summary.id):
                spec = self.store.get_spec(summary.id)  # re-read inside the lock
                if spec.status is SpecStatus.APPROVED and mode == "auto" and not self._open_system_task(spec):
                    await self._merge(spec)
                elif spec.status is SpecStatus.AWAITING_POLICY or (
                    spec.status is SpecStatus.AWAITING_OWNER and mode == "host"
                ):
                    await self._follow_host(spec)

    def _no_status(self, spec_id: str, expected: SpecStatus) -> Spec:
        """The spec re-read inside the lock: a repeated or concurrent decision gets here after the first one."""
        spec = self.store.get_spec(spec_id)
        if spec.status is not expected:
            raise InvalidTransition(f"{spec_id} is no longer {expected.value} (status {spec.status.value})")
        return spec

    def _open_system_task(self, spec: Spec) -> bool:
        return any(t.system and t.status is not TaskStatus.DONE for t in self.store.list_tasks(spec.id))

    async def _follow_host(self, spec: Spec) -> None:
        """The PR is in the host's hands: merged there, finish; closed without merge, archive."""
        try:
            state = await self.host.state(spec.pr)
        except HostError as exc:
            self._notify(spec.supervisor, spec, f"Could not check the PR of {spec.id}: {exc}")
            return
        if state == "merged":
            await self._finish_merge(spec, await self._delivery(spec, self.store.load_factory().base_branch))
        elif state == "closed":
            spec = self._change(replace(spec, pr=replace(spec.pr, status="closed")), SpecStatus.ARCHIVED)
            await self.worktrees.remove_spec(spec.id)
            self._notify(
                spec.supervisor, spec, f"The PR of {spec.id} was closed without merging on the host; spec archived."
            )

    def _change(self, spec: Spec, new_one: SpecStatus) -> Spec:
        validate_spec_transition(spec.status, new_one)
        spec = replace(spec, status=new_one)
        self.store.save_spec(spec)
        self.store.commit(f"{spec.id}: {new_one.value}")
        self.events.publish("spec", spec=spec.id, status=new_one.value, pr=spec.pr.url)
        return spec

    def _notify(self, recipient: str | None, spec: Spec, text: str) -> None:
        if not recipient:
            return
        self.mail.deliver(
            Message(
                id=str(uuid.uuid4()),
                sender=SENDER,
                recipient=recipient,
                kind=MessageKind.SYSTEM,
                text=text,
                created_at=now(),
                spec=spec.id,
            )
        )

    async def _commits(self, spec: Spec, base: str) -> list[str]:
        folder = self.worktrees.folder(spec.id, "integration")
        output = await git(folder, "log", "--reverse", "--format=%s", f"{base}..HEAD")
        return output.splitlines()

    async def _sync(self, spec: Spec) -> bool:
        """Update the base and rebase the integration. On conflict, open the sync task and return False."""
        base = self.store.load_factory().base_branch
        await self.integration.update_base(base)
        r = await self.integration.sync_with_base(spec.id, base)
        if r.ok:
            if r.rewrote:
                await self._publish_snapshot(spec.id, "synced")
            return True
        folder = self.worktrees.folder(spec.id, "integration")
        items_list = "\n".join(f"- {c}" for c in r.conflicts)
        self._system_task(
            spec,
            SYNC,
            "Sync with the base",
            TaskStatus.DOING,
            f"The base ({base}) moved and conflicts with the spec. The rebase is stopped in {folder}.\n\n"
            f"Conflicting files:\n{items_list}\n\nResolve each file keeping both intents, run the tests, "
            "git add them and call finish_sync. Do not use git rebase --abort.",
        )
        return False

    def _system_task(self, spec: Spec, kind: str, title: str, status: TaskStatus, text: str) -> None:
        supervisor = spec.supervisor or spec.owner
        task = Task(
            id=self.store.next_task_id(spec.id),
            spec=spec.id,
            title=title,
            status=status,
            assignee=supervisor if status is TaskStatus.DOING else None,
            reviewer=supervisor,
            created_by=SENDER,
            system=kind,
            body=f"## Description\n{text}\n\n## History\n",
        )
        self.store.save_task(task)
        self.store.commit(f"{spec.id}/{task.id}: system task '{title}'")
        self.events.publish("task", spec=spec.id, task=task.id, status=status.value)
        self._change(spec, SpecStatus.IN_PROGRESS)
        self._notify(supervisor, spec, f"[{spec.id} · {task.id}] {title}\n\n{text}")

    async def _merge_checks(self, spec: Spec) -> bool:
        """Run the merge checks on the synced integration. On failure, open the fix task and return False."""
        checks = self.store.load_committed_factory().checks
        if checks is None or not checks.merge:
            return True
        r = await self.checks.run(checks, self.worktrees.folder(spec.id, "integration"), spec.id, "merge")
        if r.ok:
            return True
        self._system_task(
            spec,
            MERGE_CHECKS,
            "Fix the merge checks failure",
            TaskStatus.TODO,
            "The spec branch, synced with the base, does not pass the merge checks. Assign the fix "
            "(assign_task with this task) or fix it yourself. Once it is integrated, the PR moves on.\n\n"
            + r.summary(),
        )
        return False

    async def _prepare_pr(self, spec: Spec) -> None:
        try:
            if not await self._sync(spec) or not await self._merge_checks(spec):
                return
        except GitError as exc:
            self._notify(spec.supervisor, spec, f"Could not sync {spec.id} with the base: {exc}")
            return
        if await self._qa_released(spec):
            await self._open_pr(spec)

    async def _qa_released(self, spec: Spec) -> bool:
        """Without QA configured, let it through. With only `qa_command`, the command is a check before the PR. With a
        QA agent, the spec goes to in_qa and the agent decides (with the command output, if any); the PR waits."""
        factory = self.store.load_committed_factory()
        if not factory.qa and not factory.qa_command:
            return True
        integration = self.worktrees.folder(spec.id, "integration")
        output = ""
        if factory.qa_command:
            timeout = factory.checks.timeout_s if factory.checks else Checks(factory.qa_command).timeout_s
            r = await self.checks.run(Checks(factory.qa_command, timeout), integration, spec.id, "qa")
            if not factory.qa:
                if not r.ok:
                    self._system_task(
                        spec,
                        QA_SMOKE,
                        "Fix the QA command failure",
                        TaskStatus.TODO,
                        f"The QA command (`{factory.qa_command}`) failed on the spec integration. Assign the fix "
                        f"or fix it yourself. Once it is integrated, the PR moves on.\n\n{r.summary()}",
                    )
                return r.ok
            output = f"\n\nQA command output (`{factory.qa_command}`): {'passed' if r.ok else 'FAILED'}.\n{r.summary()}"
        self._change(spec, SpecStatus.IN_QA)
        self._notify(
            factory.qa,
            spec,
            f"{spec.id} ({spec.title}) is ready for QA. The integrated code is in {integration}. Read the spec "
            "with get_spec, check each definition-of-done item by exercising the system (not just reading the diff) "
            "and decide: qa_approve, or qa_reject with one reason per problem (each reason becomes a fix task)."
            + output,
        )
        return False

    async def after_qa(self, spec_id: str, approved: bool, reasons: list[str], qa: str) -> list[str]:
        """Approved: open the PR. Rejected: each reason becomes a task and the spec goes back to in_progress. Return
        the ids of the tasks created."""
        async with self._lock(spec_id):
            spec = self._no_status(spec_id, SpecStatus.IN_QA)
            if approved:
                await self._open_pr(spec)
                return []
            created_items = [self._fix_task(spec, reason, qa, "QA") for reason in reasons]
            spec = self._change(spec, SpecStatus.IN_PROGRESS)
            items_list = "\n".join(f"- {t}: {m}" for t, m in zip(created_items, reasons, strict=True))
            self._notify(
                spec.owner or spec.supervisor,
                spec,
                f"QA rejected {spec.id}. Fix tasks created, unassigned:\n{items_list}\n\n"
                "Assign each one (assign_task). When they are all integrated, the spec goes back to QA.",
            )
            return created_items

    def _fix_task(self, spec: Spec, reason: str, author: str, source: str) -> str:
        supervisor = spec.owner or spec.supervisor
        task = Task(
            id=self.store.next_task_id(spec.id),
            spec=spec.id,
            title=f"{source}: {reason.strip().splitlines()[0][:70]}",
            status=TaskStatus.TODO,
            assignee=None,
            reviewer=supervisor,
            created_by=author,
            body=f"## Description\nRejected by {source}: {reason.strip()}\n\n"
            f"## Definition of done\n{source} approves this point.\n\n## History\n",
        )
        self.store.save_task(task)
        self.store.commit(f"{spec.id}/{task.id}: fix requested by {source}")
        self.events.publish(
            "task", spec=spec.id, task=task.id, status=task.status.value, action="created", title=task.title
        )
        return task.id

    async def _open_pr(self, spec: Spec) -> None:
        factory = self.store.load_factory()
        try:
            branch = await self.worktrees.publish(spec.id)
            pr = spec.pr
            if not pr.url:
                commits = "\n".join(f"- {c}" for c in await self._commits(spec, factory.base_branch))
                body = f"{spec.body.strip()}\n\n## Tasks (1 commit each)\n{commits}\n\n🏭 Opened by Dark Factory"
                draft = PullRequestDraft(branch, factory.base_branch, f"{spec.id}: {spec.title}", body, spec.issue)
                pr = await self.host.open_pr(draft)
                await self._comment_issue(spec, f"Dark Factory opened PR {pr.url} for {spec.id} ({spec.title}).")
        except (GitError, HostError) as exc:
            self._notify(spec.supervisor, spec, f"Could not open the PR of {spec.id}: {exc}")
            return
        spec = self._change(replace(spec, pr=replace(pr, status="open")), SpecStatus.PR_OPEN)
        spec = self._change(spec, SpecStatus.IN_REVIEW)
        integration = self.worktrees.folder(spec.id, "integration")
        self._notify(
            factory.reviewer,
            spec,
            f"Review PR {pr.url} of {spec.id} ({spec.title}). The code is in {integration} "
            f"(compare with `git diff {factory.base_branch}...HEAD`). Read the spec with get_spec and decide with "
            "review_pr (decision = 'approve' or 'request_changes', with objective comments). Also check that every "
            "business rule, decision or pattern the spec added or changed became a knowledge note (knowledge_search); "
            "if it did not, request the change.",
        )

    async def _comment_issue(self, spec: Spec, text: str) -> None:
        """Notify the source issue; a failure here does not block the PR (the link is already in the PR body)."""
        if not spec.issue:
            return
        try:
            await self.host.comment_issue(spec.issue, text)
        except HostError as exc:
            self._notify(spec.supervisor, spec, f"Could not comment on issue {spec.issue}: {exc}")

    async def _merge(self, spec: Spec) -> None:
        """Update, sync if the base moved, and merge. A git or host error leaves the spec as it was and notifies;
        the watchdog retries (`check_host`)."""
        base = self.store.load_factory().base_branch
        try:
            await self.integration.update_base(base)
            if await self.worktrees.base_moved(spec.id, base):
                if not await self._sync(spec) or not await self._merge_checks(spec):
                    return
                await self.worktrees.publish(spec.id)
            delivery = await self._delivery(spec, base)
            merged = await self.host.merge(spec.pr)
        except (GitError, HostError, OSError) as exc:
            self._notify(spec.supervisor, spec, f"The merge of {spec.id} failed ({exc}); retrying in a few minutes.")
            return
        if not merged:
            spec = self._change(spec, SpecStatus.AWAITING_POLICY)
            self._notify(
                spec.supervisor,
                spec,
                f"The PR of {spec.id} was approved, but a host policy blocked the merge. Once it is merged on the "
                "host, the factory finishes the spec.",
            )
            return
        await self._finish_merge(spec, delivery)

    async def _finish_merge(self, spec: Spec, delivery: Delivery) -> None:
        merge_sha, squashed = await self._record_merge_commits(spec)
        delivery = replace(delivery, merge_sha=merge_sha, squashed=squashed)
        spec = self._change(replace(spec, pr=replace(spec.pr, status="merged")), SpecStatus.MERGED)
        await self.worktrees.remove_spec(spec.id)
        spec = self._change(spec, SpecStatus.ARCHIVED)
        about_knowledge = self._save_to_knowledge(spec, delivery)
        self._notify(
            spec.supervisor, spec, f"{spec.id} merged and archived. Worktrees and branches removed.{about_knowledge}"
        )

    async def _record_merge_commits(self, spec: Spec) -> tuple[str | None, bool]:
        """Final snapshot of the commits, saved before the worktrees go away, with the base merge commit (and returns
        it). When the base does not contain the integration, the host squashed or rebased the PR: the merge commit
        comes from the host and the task commits stay only in the PR (`squashed`). Nothing here blocks the merge:
        it is only a record."""
        base = self.store.load_factory().base_branch
        merge_sha, squashed = None, False
        try:
            await self.integration.update_base(base)
            merge_sha = await self.integration.base_merge(spec.id, base)
            if merge_sha is None:
                merge_sha = await self.host.merge_commit(spec.pr)
                squashed = merge_sha is not None
        except Exception:
            log.warning("history: could not find the merge commit of %s", spec.id, exc_info=True)
        await self._publish_snapshot(spec.id, "merged", merge_sha=merge_sha, squashed=squashed)
        return merge_sha, squashed

    async def _publish_snapshot(self, spec_id: str, action: str, **extras: object) -> None:
        """The spec's commits in the integration, on the timeline. A failure does not stop the flow: it is a record."""
        try:
            commits = await self.integration.registered_items(spec_id)
        except Exception:
            log.warning("history: could not read the commits of %s", spec_id, exc_info=True)
            return
        publish_commits(self.events, spec_id, action, commits, **extras)

    async def _delivery(self, spec: Spec, base: str) -> Delivery:
        folder = self.worktrees.folder(spec.id, "integration")
        files = (await git(folder, "diff", "--name-only", f"{base}...HEAD")).split()
        tasks = [f"{t.id} {t.title}" for t in self.store.list_tasks(spec.id) if not t.system]
        names = {p.uuid: p.name for p in self.store.list_agents()}
        milestones = spec_milestones(self.store.runtime, spec.id, names)
        return Delivery(
            spec.id,
            spec.title,
            spec_goal(spec.body),
            tasks,
            files,
            spec.pr.url,
            milestones,
            await self._commits_by_task(spec.id),
        )

    async def _commits_by_task(self, spec_id: str) -> dict[str, list[str]]:
        """The trace for the knowledge note: task → shas in the integration. A failure does not block the merge."""
        try:
            commits = await self.integration.registered_items(spec_id)
        except Exception:
            log.warning("knowledge: could not read the commits of %s", spec_id, exc_info=True)
            return {}
        by_task: dict[str, list[str]] = {}
        for c in commits:
            if c.task:
                by_task.setdefault(c.task, []).append(c.sha)
        return by_task

    def _save_to_knowledge(self, spec: Spec, delivery: Delivery) -> str:
        """History note for the spec and curation request. Return what to tell the Supervisor."""
        factory = self.store.load_factory()
        knowledge = Knowledge(self.store.root, factory.external_knowledge, factory.base_branch)
        try:
            note, touched = record_delivery(self.store.root, knowledge.reload(), delivery)
        except (OSError, ValueError) as exc:
            return f"\n\nCould not record {spec.id} in knowledge: {exc}"
        self.store.commit(f"knowledge: history of {spec.id} ({len(touched)} node(s) touched)")
        self.events.publish("knowledge", action="history", no=note, spec=spec.id)
        report = check(knowledge.reload(), self.store.root / "repo", factory.base_branch)
        librarian = next((p for p in self.store.list_agents() if p.active and p.role == "librarian"), None)
        if librarian:
            self._notify(
                librarian.uuid,
                spec,
                f"{spec.id} was merged; its history is in `{note}`. Run knowledge_gaps and handle what you "
                "can (knowledge-curate skill); for what only the owner knows, ask your manager.",
            )
            return f"\n\nHistory in knowledge: `{note}`. The Librarian will curate it."
        if report.errors or report.gaps:
            return (
                f"\n\nHistory in knowledge: `{note}`. Knowledge has {len(report.errors)} error(s) and "
                f"{report.gaps} gap(s): run knowledge_gaps when you can."
            )
        return f"\n\nHistory in knowledge: `{note}`."
