"""Per-agent mailbox."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dark_factory.domain.models import Message, MessageKind
from dark_factory.orchestrator.mailbox import Mailbox, UnknownRecipient


def _msg(recipient: str) -> Message:
    return Message("m1", "owner", recipient, MessageKind.MESSAGE, "hi", datetime.now(UTC))


def test_message_to_an_unknown_uuid_is_refused_with_a_clear_error(tmp_path: Path) -> None:
    delivered: list[Message] = []
    inbox = Mailbox(tmp_path, delivered.append, exists=lambda uuid: uuid == "u1")
    inbox.deliver(_msg("u1"))
    with pytest.raises(UnknownRecipient, match="'u9'"):
        inbox.deliver(_msg("u9"))
    assert [m.recipient for m in delivered] == ["u1"] and inbox.pending_ones("u9") == []
