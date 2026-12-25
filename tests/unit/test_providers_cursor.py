"""Cursor adapter (`cursor-agent`): stream translation and the session configuration files."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dark_factory.providers.cursor import CursorAdapter, translate
from dark_factory.providers.isolation import Boundary, IsolationLevel
from tests.support.session import session_spec

SHELL_CALL = {"type": "tool_call", "subtype": "started", "tool_call": {"shellToolCall": {"args": {"command": "ls"}}}}


def test_result_becomes_turn_end_without_cost_and_with_the_chat_id() -> None:
    """Cursor reports no cost; telemetry estimates it from the tokens."""
    evs = translate({"type": "result", "result": "ok", "chatId": "c1"})
    assert evs[-1].kind == "turn_end" and evs[-1].cost_usd is None and evs[-1].data["session_id"] == "c1"


def test_shell_call_becomes_the_shell_tool() -> None:
    assert [(e.kind, e.data["name"]) for e in translate(SHELL_CALL)] == [("tool", "shell")]


def test_tool_call_completion_produces_no_event() -> None:
    assert translate({**SHELL_CALL, "subtype": "completed"}) == []


def test_mcp_call_carries_the_tool_name_with_an_mcp_prefix() -> None:
    mcp = {
        "type": "tool_call",
        "subtype": "started",
        "tool_call": {"mcpToolCall": {"args": {"toolName": "start_task"}}},
    }
    assert translate(mcp)[0].data == {"name": "mcp:start_task", "input": {"toolName": "start_task"}}


def test_usage_adds_cache_reads_and_writes_and_reports_no_context() -> None:
    usage = {
        "type": "result",
        "usage": {"inputTokens": 174, "outputTokens": 38, "cacheReadTokens": 13824, "cacheWriteTokens": 2},
    }
    event = translate(usage)[0]
    assert event.context is None and event.tokens_cache == 13824 + 2


def test_denied_commands_go_to_the_session_cli_json(tmp_path: Path) -> None:
    CursorAdapter()._write_mcp(session_spec(tmp_path, deny_commands=("git push",)))
    cli = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())
    assert cli["permissions"]["deny"] == ["Shell(git push)"]


def test_boundary_goes_to_cli_json_and_the_sandbox_only_at_sandbox_level(tmp_path: Path) -> None:
    rules = replace(
        session_spec(tmp_path), boundary=Boundary(IsolationLevel.RULES, tmp_path, tmp_path, (tmp_path / "x",))
    )
    CursorAdapter()._write_mcp(rules)
    deny = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())["permissions"]["deny"]
    assert f"Read({tmp_path / 'x'}/**)" in deny and f"Write({tmp_path / 'x'}/**)" in deny
    assert "--sandbox" not in CursorAdapter().arguments(rules, "hi")
    sandbox = replace(rules, boundary=Boundary(IsolationLevel.SANDBOX, tmp_path, tmp_path, ()))
    args = CursorAdapter().arguments(sandbox, "hi")
    assert args[args.index("--sandbox") + 1] == "enabled"
