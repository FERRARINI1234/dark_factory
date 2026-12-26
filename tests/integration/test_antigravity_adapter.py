"""Antigravity adapter against a fake ACP agent (tests/support/fake_acp.py) run as a real process."""

from __future__ import annotations

import asyncio
import json
import stat
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dark_factory.providers.antigravity import AntigravityAdapter
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.isolation import IsolationLevel, boundary, check_sandbox_available
from tests.support.session import session_spec

FAKE = Path(__file__).parent.parent / "support" / "fake_acp.py"
no_sandbox = check_sandbox_available()


@pytest.fixture
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AntigravityAdapter:
    monkeypatch.setenv("FAKE_ACP_LOG", str(tmp_path / "received.jsonl"))
    script = tmp_path / "agy"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return AntigravityAdapter(binary=str(script))


def _received(tmp_path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (tmp_path / "received.jsonl").read_text().splitlines()]


async def _until(adapter: AntigravityAdapter, kind: str, count: int = 1) -> list[AdapterEvent]:
    events: list[AdapterEvent] = []
    seen = 0

    async def collect() -> None:
        nonlocal seen
        async for event in adapter.events():
            events.append(event)
            seen += event.kind == kind
            if seen == count:
                return

    await asyncio.wait_for(collect(), 20)
    return events


async def test_new_session_gets_context_mcp_and_model_and_one_turn(agent: AntigravityAdapter, tmp_path: Path) -> None:
    await agent.start(session_spec(tmp_path), "hello")
    events = await _until(agent, "turn_end")
    await agent.stop()

    assert [e.kind for e in events] == ["session", "text", "usage", "turn_end"]
    assert events[0].data == {"session_id": "s-new", "model": "m"} and agent.session_id == "s-new"
    assert events[1].data["text"] == "echo: hello"
    assert (events[2].tokens_in, events[2].tokens_out, events[2].tokens_cache, events[2].context) == (10, 3, 5, 1234)
    new = next(m for m in _received(tmp_path) if m.get("method") == "session/new")["params"]
    assert new["cwd"] == str(tmp_path)
    assert new["_meta"]["antigravity"]["systemPrompt"]["append"] == "context"
    assert new["mcpServers"] == [
        {"type": "http", "name": "dark-factory", "url": "http://127.0.0.1:1/mcp/tok", "headers": []}
    ]
    model = next(m for m in _received(tmp_path) if m.get("method") == "session/set_model")["params"]
    assert model == {"sessionId": "s-new", "modelId": "m"}


async def test_a_resumed_session_drops_the_replayed_history(agent: AntigravityAdapter, tmp_path: Path) -> None:
    await agent.start(session_spec(tmp_path, resume_id="s-old"), "again")
    events = await _until(agent, "turn_end")
    await agent.stop()

    texts = [e.data["text"] for e in events if e.kind == "text"]
    assert texts == ["echo: again"] and agent.session_id == "s-old"
    assert any(m.get("method") == "session/load" for m in _received(tmp_path))


async def test_a_message_during_a_turn_waits_and_an_interrupt_cancels_it(
    agent: AntigravityAdapter, tmp_path: Path
) -> None:
    await agent.start(session_spec(tmp_path), "slow")
    await asyncio.sleep(0.5)
    await agent.send("later")
    await agent.interrupt("urgent")
    events = await _until(agent, "turn_end", 2)
    await agent.stop()

    assert [e.data["error"] for e in events if e.kind == "turn_end"] == [False, False]
    assert [e.data["text"] for e in events if e.kind == "text"] == ["echo: urgent\n\nlater"]
    assert any(m.get("method") == "session/cancel" for m in _received(tmp_path))


async def test_denied_commands_are_refused_and_others_allowed(agent: AntigravityAdapter, tmp_path: Path) -> None:
    await agent.start(session_spec(tmp_path, deny_commands=("git push",)), "run git push origin main")
    await agent.send("run git status")
    events = await _until(agent, "turn_end", 2)
    await agent.stop()

    assert [e.data["text"] for e in events if e.kind == "text"] == ["permission: deny", "permission: allow"]
    assert [e.data["name"] for e in events if e.kind == "tool"] == ["run_command", "run_command"]


async def test_the_agent_dying_closes_the_session(agent: AntigravityAdapter, tmp_path: Path) -> None:
    await agent.start(session_spec(tmp_path), "die")
    events = await _until(agent, "closed")
    await agent.stop()

    assert events[-1].data == {"code": 3, "unexpected": True}
    assert any(e.kind == "error" and e.data.get("code") == 3 for e in events)


@pytest.mark.skipif(sys.platform == "darwin" or no_sandbox is not None, reason=f"bubblewrap unavailable: {no_sandbox}")
async def test_in_the_sandbox_the_agent_reads_its_folder_but_not_the_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "fac"
    work = root / "worktrees" / "ana-1"
    work.mkdir(parents=True)
    (root / "secret.txt").write_text("TOP-SECRET")
    (work / "mine.txt").write_text("MINE")
    monkeypatch.setenv("FAKE_ACP_LOG", str(work / "received.jsonl"))
    script = work / "agy"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    limits = boundary(IsolationLevel.SANDBOX, root, work, tmp_path / "tmp")
    adapter = AntigravityAdapter(binary=str(script))

    await adapter.start(replace(session_spec(work), boundary=limits), f"read {root / 'secret.txt'}")
    await adapter.send(f"read {work / 'mine.txt'}")
    events = await _until(adapter, "turn_end", 2)
    await adapter.stop()

    texts = [e.data["text"] for e in events if e.kind == "text"]
    assert texts[0].startswith("cannot read") and texts[1] == "content: MINE"
