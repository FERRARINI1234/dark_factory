"""Budget per spec: when it is reached, only that spec stops; the others keep going.

A spec's cost is the sum of its spans (the turns of whoever works on one of its tasks). While a spec is blocked,
none of its messages wakes an agent: the scheduler holds them in `.runtime/budget/<SPEC>.jsonl` and puts them back
in the inboxes when the owner raises the budget. An agent in the middle of a turn finishes it.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

from dark_factory.domain.models import Message, MessageKind, SpecStatus
from dark_factory.orchestrator.events import Event, EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.store import jsonl_io
from dark_factory.store.codec import message_from_dict, message_to_dict
from dark_factory.store.factory_store import FactoryStore, NotFound, now
from dark_factory.telemetry.index import Telemetry

CLOSED = (SpecStatus.MERGED, SpecStatus.ARCHIVED)


class InvalidBudget(ValueError):
    pass


class Budget:
    def __init__(self, store: FactoryStore, telemetry: Telemetry, mailbox: Mailbox, events: EventBus) -> None:
        self.store = store
        self.telemetry = telemetry
        self.mailbox = mailbox
        self.events = events

    def blocked(self, spec_id: str | None) -> bool:
        if not spec_id:
            return False
        try:
            return self.store.get_spec(spec_id).budget_blocked
        except NotFound:
            return False

    def listen(self, event: Event) -> None:
        """A turn ended with a cost: check the budget of every spec that has spent something."""
        if event.kind == "agent" and event.data.get("cost_usd") is not None:
            self.check()

    def check(self) -> list[str]:
        limit_usd = self.store.load_committed_factory().budget_per_spec_usd
        if limit_usd is None:
            return []
        blocked_items = []
        for spec_id, cost in list(self.telemetry.cost_per_spec.items()):
            try:
                spec = self.store.get_spec(spec_id)
            except NotFound:
                continue
            limit = limit_usd + spec.extra_budget_usd
            if spec.budget_blocked or spec.status in CLOSED or cost < limit:
                continue
            self.store.save_spec(replace(spec, budget_blocked=True))
            self.store.commit(f"{spec.id}: blocked by the budget (US$ {cost:.2f} of US$ {limit:.2f})")
            self.events.publish("budget", spec=spec.id, reached=True, cost_usd=cost, budget_usd=limit)
            self._notify(
                spec.owner or spec.supervisor,
                f"{spec.id} reached its budget (US$ {cost:.2f} of US$ {limit:.2f}) and stopped: its messages are "
                "held until the owner raises the budget (dark-factory spec raise-budget or the button on the card). "
                "Do not continue its work; the other specs keep going.",
            )
            blocked_items.append(spec.id)
        return blocked_items

    def hold(self, message: Message) -> None:
        jsonl_io.append(self._held_items(message.spec or ""), message_to_dict(message))

    def raise_budget(self, spec_id: str, more_usd: float) -> float:
        """Add `more_usd` to the spec's budget; below the new budget, unblock it and release the held messages.
        Return the new budget."""
        if more_usd <= 0:
            raise InvalidBudget("the amount to add must be positive")
        limit_usd = self.store.load_committed_factory().budget_per_spec_usd
        if limit_usd is None:
            raise InvalidBudget("the factory has no budget_per_spec_usd")
        spec = self.store.get_spec(spec_id)
        extra = spec.extra_budget_usd + more_usd
        limit = limit_usd + extra
        cost = self.telemetry.cost_per_spec.get(spec.id, 0.0)
        blocked = cost >= limit
        self.store.save_spec(replace(spec, extra_budget_usd=extra, budget_blocked=blocked))
        self.store.commit(f"{spec.id}: budget raised by US$ {more_usd:.2f} (now US$ {limit:.2f})")
        if not blocked:
            self.events.publish("budget", spec=spec.id, reached=False, cost_usd=cost, budget_usd=limit)
            self._release_held(spec.id)
        return limit

    def _release_held(self, spec_id: str) -> None:
        file = self._held_items(spec_id)
        kept = [message_from_dict(m) for m in jsonl_io.read(file)]
        file.unlink(missing_ok=True)
        for m in kept:
            self.mailbox.deliver(m)

    def _held_items(self, spec_id: str) -> Path:
        return self.store.runtime / "budget" / f"{spec_id.upper()}.jsonl"

    def _notify(self, recipient: str | None, text: str) -> None:
        if recipient:
            self.mailbox.deliver(
                Message(
                    id=str(uuid.uuid4()),
                    sender="dark_factory",
                    recipient=recipient,
                    kind=MessageKind.SYSTEM,
                    text=text,
                    created_at=now(),
                )
            )
