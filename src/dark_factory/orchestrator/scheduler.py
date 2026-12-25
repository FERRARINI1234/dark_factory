from __future__ import annotations

import asyncio
from collections import deque
from uuid import uuid4

from dark_factory.domain.models import Message, MessageKind, SpecStatus, TaskStatus
from dark_factory.orchestrator.brakes import Brakes
from dark_factory.orchestrator.budget import Budget
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.orchestrator.supervisor import SENDER, SessionSupervisor
from dark_factory.store.factory_store import FactoryStore, NotFound, now
from dark_factory.telemetry.index import Telemetry


def format_turn(messages: list[Message], store: FactoryStore) -> str:
    blocks = []
    for m in messages:
        try:
            author = store.get_agent(m.sender)
            sender = f"{author.name} ({author.title})"
        except NotFound:
            sender = {"owner": "the factory owner", "dark_factory": "the factory"}.get(m.sender, m.sender)
        ref = " · ".join(x for x in (m.spec, m.task) if x)
        header = f"[{m.kind.value} from {sender}{' · ' + ref if ref else ''}{' · URGENT' if m.urgent else ''}]"
        blocks.append(f"{header}\n{m.text}")
    return "\n\n".join(blocks)


class Scheduler:
    """Wakes agents that have pending messages, respecting the brakes and the maximum parallelism."""

    def __init__(
        self,
        store: FactoryStore,
        mailbox: Mailbox,
        supervisor: SessionSupervisor,
        brakes: Brakes,
        telemetry: Telemetry,
        events: EventBus,
        budget: Budget | None = None,
    ) -> None:
        self.store = store
        self.budget = budget
        self.mailbox = mailbox
        self.supervisor = supervisor
        self.brakes = brakes
        self.telemetry = telemetry
        self.events = events
        self.queue: deque[str] = deque()
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def wake(self, uuid: str) -> None:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            if self._loop is None:
                raise
            self._loop.call_soon_threadsafe(self.wake, uuid)
            return
        task = self._loop.create_task(self._try(uuid))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def on_delivery(self, message: Message) -> None:
        self.wake(message.recipient)

    def on_idle(self, uuid: str) -> None:
        self.wake(uuid)
        while self.queue:
            self.wake(self.queue.popleft())

    def resume_all(self) -> None:
        for p in self.store.list_agents():
            self.wake(p.uuid)

    def resume_after_restart(self) -> None:
        """On serve: whoever had open work resumes their own session, with the list of what is pending."""
        for p in self.store.list_agents():
            if not p.active or self.supervisor.stuck(p.uuid):
                continue
            pending_items = self._pending_items(p.uuid)
            state = self.supervisor.states.read(p.uuid)
            if state.in_turn and state.last_entry:
                pending_items.append(f"the turn in progress was interrupted; its input was:\n\n{state.last_entry}")
            if pending_items or self.mailbox.pending_ones(p.uuid):
                self.supervisor.mark_for_resume(p.uuid)
            if pending_items:
                items_list = "\n".join(f"- {x}" for x in pending_items)
                self.mailbox.deliver(
                    Message(
                        id=str(uuid4()),
                        sender=SENDER,
                        recipient=p.uuid,
                        kind=MessageKind.SYSTEM,
                        text="[dark_factory] The factory restarted. Pick up where you left off. Your pending work:\n"
                        + items_list,
                        created_at=now(),
                    )
                )
        self.resume_all()

    def _pending_items(self, uuid: str) -> list[str]:
        output = []
        for spec in self.store.list_specs():
            if spec.status in (SpecStatus.ARCHIVED, SpecStatus.MERGED):
                continue
            for t in self.store.list_tasks(spec.id):
                if t.status is TaskStatus.DOING and t.assignee == uuid and not t.awaiting_review:
                    output.append(f'{spec.id}/{t.id} "{t.title}" is in progress with you')
                elif t.status is TaskStatus.DOING and t.awaiting_review and t.reviewer == uuid:
                    output.append(f'{spec.id}/{t.id} "{t.title}" awaits your review (integrate or return it)')
        return output

    async def _try(self, uuid: str) -> None:
        async with self._lock:
            if self.brakes.check_budget(self.telemetry.total_cost):
                self.events.publish("factory", paused=True, reason=self.brakes.reason)
            if self.brakes.paused:
                return
            pending_ones = self.mailbox.pending_ones(uuid)
            if not pending_ones:
                return
            if not self.store.get_agent(uuid).active or self.supervisor.stuck(uuid):
                return
            # a message held by the budget does not count: it will not be delivered now
            urgent = any(m.urgent and not self._held(m) for m in pending_ones)
            if self.supervisor.busy(uuid) and not urgent:
                return
            parallelism = self.store.load_factory().max_parallel
            if not self.supervisor.busy(uuid) and self.supervisor.busy_count >= parallelism:
                if uuid not in self.queue:
                    self.queue.append(uuid)
                return
            free = self._without_held(pending_ones)
            self.mailbox.confirm(uuid, len(pending_ones))
            if not free:
                return
            text = format_turn(free, self.store)
            pending_ones = free
        self.events.publish("turn", agent=uuid, messages=len(pending_ones))
        await self.supervisor.send(uuid, text, urgent=urgent)

    def _held(self, m: Message) -> bool:
        return self.budget is not None and self.budget.blocked(m.spec)

    def _without_held(self, pending_ones: list[Message]) -> list[Message]:
        """Hold the messages of specs blocked by the budget and return the others."""
        if self.budget is None:
            return pending_ones
        free = []
        for m in pending_ones:
            if self._held(m):
                self.budget.hold(m)
            else:
                free.append(m)
        return free

    @property
    def in_progress(self) -> bool:
        """Something will still happen without outside input: a turn, a pending delivery or a scheduled resume."""
        return bool(self._tasks or self.supervisor.pending_resumes) or self.supervisor.busy_count > 0
