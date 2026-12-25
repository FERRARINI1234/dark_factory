"""An agent without a task awaits orders; past the factory's limit, its manager is notified once."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from dark_factory.domain.models import Agent, Factory, Message, MessageKind, SpecStatus, TaskStatus
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.store.factory_store import FactoryStore

WAITING = "awaiting_orders"
SENDER = "dark_factory"
FILE = "idle.json"
CLOSED_SPECS = (SpecStatus.MERGED,)


def has_open_task(store: FactoryStore, uuid: str) -> bool:
    """Assigned to an unfinished task of a spec that is not merged yet."""
    for spec in store.list_specs():
        if spec.status in CLOSED_SPECS:
            continue
        if any(t.assignee == uuid and t.status is not TaskStatus.DONE for t in store.list_tasks(spec.id)):
            return True
    return False


def protected(factory: Factory) -> set[str]:
    """Who is neither counted nor can be dismissed: the Supervisor, the PR reviewer and QA."""
    return {u for u in (factory.supervisor, factory.reviewer, factory.qa) if u}


class Idleness:
    """Keeps in `.runtime/idle.json` since when each agent has had no open task."""

    def __init__(self, store: FactoryStore, mailbox: Mailbox, events: EventBus) -> None:
        self.store = store
        self.mailbox = mailbox
        self.events = events
        self.file = store.runtime / FILE

    def label(self, uuid: str) -> str:
        """An agent's state between turns: `awaiting_orders` without an open task, `idle` with one."""
        return "idle" if has_open_task(self.store, uuid) else WAITING

    def check(self, now: datetime) -> list[str]:
        """Update each agent's count and notify the manager of whoever passed the limit. Return who was notified."""
        factory = self.store.load_factory()
        data = self._read()
        untouchable = protected(factory)
        notified: list[str] = []
        for p in self.store.list_agents():
            if not p.active or p.uuid in untouchable or has_open_task(self.store, p.uuid):
                data.pop(p.uuid, None)
                continue
            record = data.setdefault(p.uuid, {"since": now.isoformat(), "notified": False})
            hours = (now - datetime.fromisoformat(record["since"])).total_seconds() / 3600
            if factory.idle_max_hours is not None and hours >= factory.idle_max_hours and not record.get("notified"):
                record["notified"] = True
                self._notify(p, hours)
                notified.append(p.uuid)
        self._write(data)
        return notified

    def waiting_since(self, uuid: str) -> datetime | None:
        record = self._read().get(uuid)
        return datetime.fromisoformat(record["since"]) if record else None

    def _notify(self, p: Agent, hours: float) -> None:
        text = (
            f"[dark_factory] {p.name} has been awaiting orders for {hours:.0f} h, with no task. "
            f"Assign a task to {p.name} or dismiss them with dismiss_agent."
        )
        self.events.publish("agent", agent=p.uuid, status=WAITING, notice="idleness", hours=round(hours, 1))
        if p.manager:
            self.mailbox.deliver(
                Message(str(uuid4()), SENDER, p.manager, MessageKind.SYSTEM, text, datetime.now().astimezone())
            )

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict[str, dict[str, Any]]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
