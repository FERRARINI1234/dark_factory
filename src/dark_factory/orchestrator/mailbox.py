from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from dark_factory.domain.models import Message
from dark_factory.store import jsonl_io
from dark_factory.store.codec import message_from_dict, message_to_dict


class UnknownRecipient(ValueError):
    """A message addressed to a uuid that belongs to no agent of the factory."""


class Mailbox:
    """One inbox per agent in .runtime/inboxes/<uuid>.jsonl; the cursor guarantees exactly-once delivery."""

    def __init__(
        self,
        runtime: Path,
        on_delivery: Callable[[Message], None] | None = None,
        exists: Callable[[str], bool] | None = None,
    ) -> None:
        self.folder = runtime / "inboxes"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.on_delivery = on_delivery
        self.exists = exists

    def _inbox(self, uuid: str) -> Path:
        return self.folder / f"{uuid}.jsonl"

    def _cursor(self, uuid: str) -> Path:
        return self.folder / f"{uuid}.cursor"

    def deliver(self, message: Message) -> None:
        """Refuse an unknown recipient here, with a clear error, before it becomes an orphan task in the scheduler."""
        if self.exists is not None and not self.exists(message.recipient):
            raise UnknownRecipient(f"There is no agent with id '{message.recipient}' to receive the message.")
        jsonl_io.append(self._inbox(message.recipient), message_to_dict(message))
        if self.on_delivery:
            self.on_delivery(message)

    def pending_ones(self, uuid: str) -> list[Message]:
        read_items = int(self._cursor(uuid).read_text() or 0) if self._cursor(uuid).exists() else 0
        return [message_from_dict(m) for m in list(jsonl_io.read(self._inbox(uuid)))[read_items:]]

    def confirm(self, uuid: str, amount: int) -> None:
        read_items = int(self._cursor(uuid).read_text() or 0) if self._cursor(uuid).exists() else 0
        self._cursor(uuid).write_text(str(read_items + amount))

    def history(self, uuid: str) -> list[Message]:
        return [message_from_dict(m) for m in jsonl_io.read(self._inbox(uuid))]
