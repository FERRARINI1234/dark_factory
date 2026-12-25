"""Cursor adapter against a fake executable that prints NDJSON: process, stream and unexpected exit."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from dark_factory.providers.cursor import CursorAdapter
from tests.support.session import fake_cli, session_spec

pytestmark = pytest.mark.posix

FIX = Path(__file__).parent.parent / "fixtures" / "streams"


async def test_full_turn_translates_events_keeps_the_session_and_the_next_turn_resumes(tmp_path: Path) -> None:
    lines: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-9", "model": "m"},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}},
        {
            "type": "result",
            "subtype": "success",
            "result": "done",
            "session_id": "chat-9",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        },
    ]
    a = CursorAdapter(binary=fake_cli(tmp_path, lines))
    await a.start(session_spec(tmp_path), "do X")
    kinds = []
    async for ev in a.events():
        kinds.append(ev.kind)
        if ev.kind == "turn_end":
            break
    await a.stop()
    assert kinds == ["session", "text", "usage", "turn_end"]
    assert a.session_id == "chat-9"
    assert json.loads((tmp_path / "rt" / ".cursor" / "mcp.json").read_text())["mcpServers"]["dark-factory"]
    assert "--resume" in a.arguments(session_spec(tmp_path), "next")


async def test_process_that_dies_without_result_closes_the_session_as_unexpected(tmp_path: Path) -> None:
    """Without `result` the turn did not end: the supervisor treats it as a crash and resumes by `session_id`."""
    lines: list[dict[str, object]] = [{"type": "system", "subtype": "init", "session_id": "chat-7", "model": "m"}]
    a = CursorAdapter(binary=fake_cli(tmp_path, lines))
    await a.start(session_spec(tmp_path), "do X")
    events = []
    async for ev in a.events():
        events.append(ev)
        if ev.kind == "closed":
            break
    await a.stop()
    assert events[-1].data["unexpected"] is True and a.session_id == "chat-7"


async def test_cli_that_writes_a_lot_to_stderr_does_not_hang_the_turn(tmp_path: Path) -> None:
    lines: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-1", "model": "m"},
        {"type": "result", "subtype": "success", "result": "ok", "session_id": "chat-1", "usage": {}},
    ]
    noise = "import sys\nsys.stderr.write('x' * 300_000)\nsys.stderr.flush()"
    a = CursorAdapter(binary=fake_cli(tmp_path, lines, before=noise))
    await a.start(session_spec(tmp_path), "do X")
    kinds = []
    async with asyncio.timeout(10):
        async for ev in a.events():
            kinds.append(ev.kind)
            if ev.kind == "turn_end":
                break
    await a.stop()
    assert "turn_end" in kinds


async def test_missing_binary_becomes_an_error_and_closes_the_session(tmp_path: Path) -> None:
    a = CursorAdapter(binary=str(tmp_path / "missing"))
    await a.start(session_spec(tmp_path), "do X")
    kinds = []
    async with asyncio.timeout(10):
        async for ev in a.events():
            kinds.append(ev.kind)
            if ev.kind == "closed":
                break
    await a.stop()
    assert kinds == ["error", "closed"]


async def test_messages_during_a_turn_become_one_next_turn_with_all_of_them(tmp_path: Path) -> None:
    argv = tmp_path / "argv.jsonl"
    lines: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-2", "model": "m"},
        {"type": "result", "subtype": "success", "result": "ok", "session_id": "chat-2", "usage": {}},
    ]
    writes = f"import json, sys, time\nopen({str(argv)!r}, 'a').write(json.dumps(sys.argv) + '\\n')\ntime.sleep(0.3)"
    a = CursorAdapter(binary=fake_cli(tmp_path, lines, before=writes))
    await a.start(session_spec(tmp_path), "first")
    await a.send("m1")
    await a.send("m2")
    ends = 0
    async with asyncio.timeout(10):
        async for ev in a.events():
            ends += ev.kind == "turn_end"
            if ends == 2:
                break
    await a.stop()
    calls = [json.loads(line) for line in argv.read_text().splitlines()]
    assert len(calls) == 2
    assert calls[1][-1] == "m1\n\nm2" and calls[1][-2] == "--" and "chat-2" in calls[1]
