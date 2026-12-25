"""`check-providers` against a fake CLI: the contract passes, and a stream field that changes is reported."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.domain.models import Provider
from dark_factory.providers.contract import check, read_validated, write_validated
from tests.support.session import fake_cli

pytestmark = pytest.mark.posix

INIT: dict[str, object] = {"type": "system", "subtype": "init", "session_id": "chat-9", "model": "composer-2.5"}
RESULT: dict[str, object] = {
    "type": "result",
    "subtype": "success",
    "result": "ready",
    "session_id": "chat-9",
    "usage": {"inputTokens": 10, "outputTokens": 3},
}


def _text(kind: str) -> dict[str, object]:
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": kind, "text": "ready"}]}}


async def test_cli_that_meets_the_contract_passes_and_its_version_is_saved(tmp_path: Path) -> None:
    binary = fake_cli(tmp_path, [INIT, _text("text"), RESULT])
    v = await check(Provider.CURSOR, tmp_path / "v", binary=binary)
    assert v.ok, v.problems
    write_validated(v)
    assert "validated_at" in read_validated()["cursor"]


async def test_changed_text_field_is_reported_naming_the_field(tmp_path: Path) -> None:
    binary = fake_cli(tmp_path, [INIT, _text("output_text"), RESULT])
    v = await check(Provider.CURSOR, tmp_path / "v", binary=binary)
    assert not v.ok
    assert any("no response text" in p and "text field" in p for p in v.problems)


async def test_missing_session_id_cannot_be_resumed_and_is_reported(tmp_path: Path) -> None:
    no_session = {k: v for k, v in RESULT.items() if k != "session_id"}
    init = {k: v for k, v in INIT.items() if k != "session_id"}
    binary = fake_cli(tmp_path, [init, _text("text"), no_session])
    v = await check(Provider.CURSOR, tmp_path / "v", binary=binary)
    assert not v.ok
    assert any("no session_id" in p and "'session_id' field" in p for p in v.problems)
