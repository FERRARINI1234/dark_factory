from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from dark_factory.catalog.roles import Catalog
from dark_factory.domain.models import Agent, Factory, Message, MessageKind, worktree_name
from dark_factory.mcp_server.server import Tokens
from dark_factory.orchestrator.context_guard import RESUMED, ContextGuard
from dark_factory.orchestrator.events import Event, EventBus
from dark_factory.orchestrator.retry import RetryPolicy
from dark_factory.orchestrator.session_state import SessionStates
from dark_factory.prompting.compose import SessionContext, compose_context
from dark_factory.providers.base import AdapterEvent, ProviderAdapter, SessionSpec
from dark_factory.providers.isolation import IsolationLevel, boundary, effective_level, temp_of
from dark_factory.store import jsonl_io
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry import pricing
from dark_factory.telemetry.index import Telemetry

SENDER = "dark_factory"
CRASH_NOTICE = "[dark_factory] Your session crashed and was resumed. Pick up where you left off."
UNSTUCK_NOTICE = "[dark_factory] The factory owner unstuck you. Pick up where you left off."
STATUS_REQUEST = (
    "[dark_factory] Your turn has run past the time limit. Stop what you are doing and answer in one sentence: "
    "where you are and what is left."
)


class Phase(Enum):
    NORMAL = "normal"
    ASKED_HANDOFF = "asked_handoff"


@dataclass
class Session:
    agent: Agent
    adapter: ProviderAdapter
    busy: bool = False
    phase: Phase = Phase.NORMAL
    context: int = 0
    turns: int = 0
    renewed: bool = False
    turn_in: int = 0
    turn_out: int = 0
    turn_cache: int = 0
    turn_since: datetime | None = None
    alerted_at: datetime | None = None
    consumer: asyncio.Task[None] | None = field(default=None, repr=False)


class SessionSupervisor:
    """Lifecycle of each agent's session: start, deliver turns, interrupt, renew and close.
    Turns provider events into telemetry and UI events."""

    def __init__(
        self,
        store: FactoryStore,
        create_adapter: Callable[[Agent], ProviderAdapter],
        tokens: Tokens,
        url_mcp: str,
        telemetry: Telemetry,
        events: EventBus,
        on_idle: Callable[[str], None],
        notify: Callable[[Message], None] | None = None,
        paused: Callable[[], bool] = lambda: False,
        idle_label: Callable[[str], str] = lambda _uuid: "idle",
    ) -> None:
        self.store = store
        self.create_adapter = create_adapter
        self.tokens = tokens
        self.url_mcp = url_mcp.rstrip("/")
        self.telemetry = telemetry
        self.events = events
        self.on_idle = on_idle
        self.notify = notify
        self.paused = paused
        self.idle_label = idle_label
        self.current_task: dict[str, tuple[str, str]] = {}
        """Agent → (spec, task) it started last: goes into the spans, for per-task metrics."""
        self.sessions: dict[str, Session] = {}
        self.states = SessionStates(store.runtime)
        self._resumed: set[asyncio.Task[None]] = set()
        self.pending_resumes: set[str] = set()
        """Agents with a scheduled resume (call_later) that has not fired yet."""
        self._reopen: set[str] = set()
        for uuid in self.states.stuck_items():
            self.telemetry.agents[uuid].status = "stuck"

    def stuck(self, uuid: str) -> bool:
        return self.states.read(uuid).stuck

    def mark_for_resume(self, uuid: str) -> None:
        """The next session of this agent resumes the previous one (session_id) instead of starting from scratch."""
        if self.states.read(uuid).session_id:
            self._reopen.add(uuid)

    def busy(self, uuid: str) -> bool:
        s = self.sessions.get(uuid)
        return bool(s and s.busy)

    @property
    def busy_count(self) -> int:
        return sum(1 for s in self.sessions.values() if s.busy)

    def _guard(self) -> ContextGuard:
        return ContextGuard(self.store.load_factory().compaction_pct)

    def _specification(self, agent: Agent, handoff: str | None, resume_id: str | None) -> SessionSpec:
        factory = self.store.load_factory()
        session_dir = self.store.runtime / "sessions" / agent.uuid
        session_dir.mkdir(parents=True, exist_ok=True)
        context = compose_context(
            SessionContext(
                agent=agent,
                role=Catalog(factory).resolver(agent.role),
                memory=self.store.read_memory(agent.uuid),
                manager=self.store.get_agent(agent.manager) if agent.manager else None,
                reports=tuple(p for p in self.store.list_agents() if p.manager == agent.uuid and p.active),
                handoff=handoff,
                map_data=self.store.read_map(),
                language=factory.language,
            )
        )
        context_file = session_dir / "context.md"
        context_file.write_text(context, encoding="utf-8")
        cwd = self.store.root / "worktrees" / worktree_name(agent)
        cwd.mkdir(parents=True, exist_ok=True)
        temp = temp_of(agent.uuid)
        committed = self.store.load_committed_factory()
        limits = boundary(
            effective_level(IsolationLevel(committed.isolation), agent.provider.value),
            self.store.root,
            cwd,
            temp,
            committed.sandbox.deny_read,
            integration_writable=_works_in_integration(agent, committed, self.store.list_agents()),
        )
        token = self.tokens.emit(agent.uuid)
        servers: dict[str, dict[str, Any]] = {
            name: factory.available_mcps[name] for name in agent.mcps if name in factory.available_mcps
        }
        servers["dark-factory"] = {"type": "http", "url": f"{self.url_mcp}/{token}"}
        return SessionSpec(
            agent.uuid,
            cwd,
            agent.model,
            context_file,
            session_dir,
            servers,
            resume_id,
            committed.sandbox.deny,
            limits,
        )

    async def _start(
        self, agent: Agent, message: str, handoff: str | None = None, resume_id: str | None = None
    ) -> Session:
        adapter = self.create_adapter(agent)
        session = Session(agent, adapter, renewed=handoff is not None)
        self.sessions[agent.uuid] = session
        session.consumer = asyncio.create_task(self._consume(session))
        self._mark_busy(session)
        await adapter.start(self._specification(agent, handoff, resume_id), message)
        return session

    def _mark_busy(self, session: Session) -> None:
        session.busy = True
        session.turn_since = datetime.now().astimezone()
        state = self.telemetry.agents[session.agent.uuid]
        state.status, state.turn_since = "working", session.turn_since
        self.events.publish("agent", agent=session.agent.uuid, status="working")

    def _conversation(self, uuid: str, role: str, text: str) -> None:
        jsonl_io.append(
            self.store.runtime / "sessions" / uuid / "conversation.jsonl",
            {"role": role, "text": text, "at": datetime.now().astimezone().isoformat()},
        )

    def conversation(self, uuid: str) -> list[dict[str, str]]:
        return list(jsonl_io.read(self.store.runtime / "sessions" / uuid / "conversation.jsonl"))

    async def send(self, uuid: str, text: str, urgent: bool = False) -> None:
        self._conversation(uuid, "entry", text)
        self.states.update(uuid, last_entry=text, in_turn=True)
        session = self.sessions.get(uuid)
        if session is None:
            resume_id = self.states.read(uuid).session_id if uuid in self._reopen else None
            self._reopen.discard(uuid)
            await self._start(self.store.get_agent(uuid), text, resume_id=resume_id)
            return
        if session.busy and urgent:
            await session.adapter.interrupt(text)
            return
        self._mark_busy(session)
        await session.adapter.send(text)

    async def _consume(self, session: Session) -> None:
        async for ev in session.adapter.events():
            await self._handle(session, ev)

    async def _handle(self, session: Session, ev: AdapterEvent) -> None:
        uuid = session.agent.uuid
        state = self.telemetry.agents[uuid]
        if ev.kind == "session":
            state.session_id = ev.data.get("session_id")
            if state.session_id:
                self.states.update(uuid, session_id=state.session_id)
        elif ev.kind == "usage":
            session.turn_in += ev.tokens_in
            session.turn_out += ev.tokens_out
            session.turn_cache = max(session.turn_cache, ev.tokens_cache)
            if ev.context is not None:
                session.context = state.context = ev.context
        elif ev.kind in ("text", "tool", "error"):
            if ev.kind == "text":
                self._conversation(uuid, "agent", str(ev.data.get("text", "")))
            elif ev.kind == "tool":
                self._conversation(uuid, "tool", str(ev.data.get("name", "")))
            self.events.publish("trace", agent=uuid, event=ev.kind, data=ev.data)
        elif ev.kind == "turn_end":
            await self._turn_end(session, ev)
        elif ev.kind == "closed":
            if self.sessions.get(uuid) is session:
                self.sessions.pop(uuid)
            self.tokens.revoke_from_agent(uuid)
            if ev.data.get("unexpected"):
                self._schedule_resume(uuid, ev.data.get("code"))
            else:
                state.status = self.idle_label(uuid)
                self.events.publish("agent", agent=uuid, status="closed")

    # ---------- provider crash, stuck agent and resume ----------
    def _schedule_resume(self, uuid: str, code: object) -> None:
        attempt = self.states.read(uuid).attempts + 1
        delay = RetryPolicy(self.store.load_factory().provider_retries).next_one(attempt)
        if delay is None:
            self._mark_stuck(uuid, f"the provider crashed {attempt - 1} times in a row (last code {code})")
            return
        self.states.update(uuid, attempts=attempt)
        self.telemetry.agents[uuid].status = "resuming"
        self.events.publish("agent", agent=uuid, status="resuming", attempt=attempt, delay_s=delay)
        self.pending_resumes.add(uuid)
        asyncio.get_running_loop().call_later(delay, self._fire_resume, uuid)

    def _fire_resume(self, uuid: str) -> None:
        self.pending_resumes.discard(uuid)
        task = asyncio.get_running_loop().create_task(self._resume(uuid, CRASH_NOTICE))
        self._resumed.add(task)
        task.add_done_callback(self._resumed.discard)

    async def _resume(self, uuid: str, notice: str) -> None:
        if uuid in self.sessions:
            return
        state = self.states.read(uuid)
        message = notice if not state.last_entry else f"{notice}\n\nYour last input was:\n\n{state.last_entry}"
        if self.paused():
            self._postpone_resume(uuid, message)
            return
        try:
            await self._start(self.store.get_agent(uuid), message, resume_id=state.session_id)
        except Exception as exc:  # the provider did not even start: counts as one more crash
            self.events.publish("trace", agent=uuid, event="error", data={"stderr": repr(exc)})
            self.sessions.pop(uuid, None)
            self._schedule_resume(uuid, repr(exc))

    def _postpone_resume(self, uuid: str, message: str) -> None:
        """The factory is paused (or at its budget): do not open a session, which would spend money. The resume
        becomes a message in the agent's inbox, and the scheduler wakes the agent, in the same session, when the
        factory resumes."""
        self.mark_for_resume(uuid)
        status = self.telemetry.agents[uuid].status = self.idle_label(uuid)
        self.events.publish("agent", agent=uuid, status=status, resumed="postponed by pause")
        if self.notify:
            self.notify(
                Message(
                    id=str(uuid4()),
                    sender=SENDER,
                    recipient=uuid,
                    kind=MessageKind.SYSTEM,
                    text=message,
                    created_at=datetime.now().astimezone(),
                )
            )

    async def get_stuck(self, uuid: str, reason: str) -> None:
        """Close the session and leave the agent stuck until the owner resumes it."""
        await self.close(uuid)
        self._mark_stuck(uuid, reason)

    def _mark_stuck(self, uuid: str, reason: str) -> None:
        self.states.update(uuid, stuck=True, reason=reason, attempts=0)
        state = self.telemetry.agents[uuid]
        state.status, state.turn_since = "stuck", None
        self.events.publish("agent", agent=uuid, status="stuck", reason=reason)
        if uuid in self.current_task:
            spec, task = self.current_task[uuid]
            self.events.publish("stuck", spec=spec, task=task, agent=uuid, reason=reason)
        agent = self.store.get_agent(uuid)
        if self.notify and agent.manager:
            self.notify(
                Message(
                    id=str(uuid4()),
                    sender=SENDER,
                    recipient=agent.manager,
                    kind=MessageKind.SYSTEM,
                    text=f"{agent.name} is stuck: {reason}. The factory owner needs to resume them; "
                    "reassign urgent work if it cannot wait.",
                    created_at=datetime.now().astimezone(),
                )
            )
        self.on_idle(uuid)

    async def resume_agent(self, uuid: str) -> None:
        """Unstick the agent and resume its session by session_id, with the last input."""
        self.states.update(uuid, stuck=False, reason=None, attempts=0)
        status = self.telemetry.agents[uuid].status = self.idle_label(uuid)
        self.events.publish("agent", agent=uuid, status=status)
        await self.close(uuid)
        if self.states.read(uuid).last_entry:
            await self._resume(uuid, UNSTUCK_NOTICE)
        else:
            self.on_idle(uuid)

    def record_task(self, event: Event) -> None:
        """Bus listener: the task the agent started becomes its current task."""
        if event.kind == "task" and event.data.get("action") == "started" and event.data.get("assignee"):
            self.current_task[event.data["assignee"]] = (event.data["spec"], event.data["task"])

    async def check_turns(self, now: datetime) -> None:
        """Watchdog: a turn over the time limit gets a status request; with no answer in the same time, it is stuck."""
        limit = self.store.load_factory().turn_timeout_s
        for uuid, session in list(self.sessions.items()):
            if not session.busy or session.turn_since is None:
                continue
            if session.alerted_at is None and (now - session.turn_since).total_seconds() > limit:
                session.alerted_at = now
                self.events.publish("agent", agent=uuid, status="alerted")
                await session.adapter.interrupt(STATUS_REQUEST)
            elif session.alerted_at is not None and (now - session.alerted_at).total_seconds() > limit:
                await self.get_stuck(uuid, f"turn without an answer for more than {2 * limit} s")

    async def _turn_end(self, session: Session, ev: AdapterEvent) -> None:
        agent = session.agent
        factory = self.store.load_factory()
        cost = ev.cost_usd
        if cost is None:
            cost = pricing.estimate(
                agent.model, session.turn_in, session.turn_out, session.turn_cache, factory.prices_usd_per_mtok
            )
        duration = (datetime.now().astimezone() - session.turn_since).total_seconds() if session.turn_since else 0.0
        self.telemetry.record_span(
            {
                "agent": agent.uuid,
                "kind": "turn",
                "model": agent.model,
                "provider": agent.provider.value,
                **dict(zip(("spec", "task"), self.current_task.get(agent.uuid, ()), strict=False)),
                "tokens_in": session.turn_in + session.turn_cache,
                "tokens_out": session.turn_out,
                "cost_usd": cost,
                "duration_s": duration,
                "context": session.context,
                "error": bool(ev.data.get("error")),
            }
        )
        session.turn_in = session.turn_out = session.turn_cache = 0
        session.alerted_at = None
        self.states.update(agent.uuid, attempts=0, in_turn=False)
        session.turns += 1
        session.busy = False
        state = self.telemetry.agents[agent.uuid]
        state.status, state.turn_since = self.idle_label(agent.uuid), None
        self.events.publish("agent", agent=agent.uuid, status=state.status, cost_usd=state.cost_usd)

        guard = self._guard()
        if session.phase is Phase.ASKED_HANDOFF:
            await self._renew(session)
        elif self._can_renew(session) and guard.needs_renewal(session.context, agent.context_window_max):
            session.phase = Phase.ASKED_HANDOFF
            self._mark_busy(session)
            ask = guard.ask(session.context, agent.context_window_max) + self._consolidation_request(agent)
            await session.adapter.send(ask)
        else:
            self.on_idle(agent.uuid)

    def _consolidation_request(self, agent: Agent) -> str:
        """Memory over the factory's limit: the handoff request comes with a request to consolidate it."""
        lines = len(self.store.read_memory(agent.uuid).splitlines())
        limit = self.store.load_factory().memory_max_lines
        if lines <= limit:
            return ""
        return (
            f"\n\nYour memory has {lines} lines (limit {limit}). Before the handoff, consolidate it: what matters to "
            "the whole team goes into knowledge (knowledge_save); then call rewrite_memory with the trimmed version."
        )

    @staticmethod
    def _can_renew(session: Session) -> bool:
        """The first turn of a freshly renewed session does not ask for another handoff: avoids a renewal loop."""
        return not (session.renewed and session.turns == 1)

    async def _renew(self, session: Session) -> None:
        uuid = session.agent.uuid
        file = self.store.runtime / "sessions" / uuid / "handoff.md"
        handoff = file.read_text(encoding="utf-8") if file.exists() else "(the previous session left no handoff)"
        await self.close(uuid)
        self.events.publish("agent", agent=uuid, status="renewed")
        await self._start(self.store.get_agent(uuid), RESUMED, handoff=handoff)

    async def close(self, uuid: str) -> None:
        session = self.sessions.pop(uuid, None)
        self.tokens.revoke_from_agent(uuid)
        if session is None:
            return
        await session.adapter.stop()
        if session.consumer and session.consumer is not asyncio.current_task():
            session.consumer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await session.consumer

    async def close_all(self) -> None:
        for uuid in list(self.sessions):
            await self.close(uuid)


def _works_in_integration(agent: Agent, factory: Factory, team: Sequence[Agent]) -> bool:
    """Managers (they integrate and resolve conflicts), QA and the PR reviewer run things in the integration
    worktrees; the other agents only read them."""
    return agent.uuid in (factory.supervisor, factory.qa, factory.reviewer) or any(
        a.manager == agent.uuid and a.active for a in team
    )
