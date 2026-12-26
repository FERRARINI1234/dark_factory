"""Antigravity adapter (`agy acp`): translating recorded ACP streams, the command policy and the MCP format."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dark_factory.providers.antigravity import TurnTranslator, decide, mcp_servers
from dark_factory.providers.base import AdapterEvent

RECORDED_STREAMS = Path(__file__).parent.parent / "fixtures" / "streams"


def _messages(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (RECORDED_STREAMS / name).read_text().splitlines()]


def _translate_last_turn(name: str) -> list[AdapterEvent]:
    """Feeds the updates after the last `session/load` or `session/new` answer, then the prompt result."""
    messages = _messages(name)
    start = max(i for i, m in enumerate(messages) if "sessionId" in (m.get("result") or {}))
    translator, events = TurnTranslator(), []
    for m in messages[start + 1 :]:
        if m.get("method") == "session/update":
            events += translator.update(m["params"]["update"])
        elif "stopReason" in (m.get("result") or {}):
            events += translator.finish(m["result"], "s-1")
    return events


def test_recorded_turn_with_tools_sends_one_tool_event_per_call_and_the_text_once() -> None:
    events = _translate_last_turn("antigravity_tools.jsonl")

    tools = [e.data["name"] for e in events if e.kind == "tool"]
    assert tools == ["read_file", "write_file", "run_command", "run_command"]
    assert events[-2].kind == "usage" and events[-1].kind == "turn_end"
    texts = [e.data["text"] for e in events if e.kind == "text"]
    assert len(texts) == 1 and texts[0].startswith("Here are the results") and "notes.txt" in texts[0]
    usage = events[-2]
    assert usage.tokens_in > 0 and usage.tokens_out > 0 and usage.context is not None
    assert events[-1].data == {"error": False, "session_id": "s-1"}


def test_resumed_turn_reads_only_the_new_answer() -> None:
    events = _translate_last_turn("antigravity_resume.jsonl")

    assert [e.kind for e in events] == ["text", "usage", "turn_end"]
    assert "kiwi" in events[0].data["text"]


def test_a_turn_that_stops_for_another_reason_ends_with_an_error() -> None:
    events = TurnTranslator().finish({"stopReason": "refusal", "usage": {}}, None)
    assert events[-1].data["error"] is True and events[-1].kind == "turn_end"


def test_recorded_permission_request_for_a_denied_command_is_refused() -> None:
    request = next(m for m in _messages("antigravity_denied.jsonl") if m.get("method") == "session/request_permission")
    tool_call = request["params"]["toolCall"]
    assert decide(tool_call, ("cat",)) is False
    assert decide(tool_call, ("git push",)) is True


def test_the_policy_looks_at_every_part_of_the_command_line() -> None:
    def run(line: str) -> dict[str, Any]:
        return {"kind": "execute", "rawInput": {"CommandLine": line}}

    deny = ("git push", "dark-factory serve")
    assert decide(run("git status && git  push origin main"), deny) is False
    assert decide(run("echo ok | dark-factory serve"), deny) is False
    assert decide(run("git pushy"), deny) is True
    assert decide(run("echo 'git push'"), deny) is True
    assert decide({"kind": "read", "rawInput": {"Path": "/etc/passwd"}}, deny) is True


def test_mcp_servers_use_the_acp_format() -> None:
    converted = mcp_servers(
        {
            "dark-factory": {"type": "http", "url": "http://127.0.0.1:7777/mcp/t"},
            "files": {"command": "npx", "args": ["-y", "srv"], "env": {"ROOT": "/tmp/df"}},
        }
    )
    assert converted == [
        {"type": "http", "name": "dark-factory", "url": "http://127.0.0.1:7777/mcp/t", "headers": []},
        {"name": "files", "command": "npx", "args": ["-y", "srv"], "env": [{"name": "ROOT", "value": "/tmp/df"}]},
    ]
