"""Claude Code adapter: stream-json translation and command-line arguments."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dark_factory.providers import claude
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.isolation import Boundary, IsolationLevel
from tests.support.session import session_spec

RECORDED_STREAMS = Path(__file__).parent.parent / "fixtures" / "streams"
"""Recorded `claude -p --output-format stream-json` streams, to translate without calling the CLI."""


def _translate_recorded(name: str) -> list[AdapterEvent]:
    cost = 0.0
    output: list[AdapterEvent] = []
    for line in (RECORDED_STREAMS / name).read_text().splitlines():
        evs, cost = claude.translate(json.loads(line), cost)
        output += evs
    return output


def test_recorded_turn_becomes_session_text_usage_and_turn_end_with_cost() -> None:
    evs = _translate_recorded("claude_simple.jsonl")
    kinds = [e.kind for e in evs]
    assert kinds[0] == "session" and "text" in kinds and "usage" in kinds and kinds[-1] == "turn_end"
    assert evs[0].data["session_id"]
    usage = next(e for e in evs if e.kind == "usage")
    assert usage.context and usage.context > 20_000
    assert evs[-1].cost_usd and evs[-1].cost_usd > 0


def test_each_turn_cost_is_the_delta_of_the_session_total() -> None:
    """Claude's `total_cost_usd` accumulates over the session; the 2nd turn costs only the difference."""
    ends = [e for e in _translate_recorded("claude_multiturn.jsonl") if e.kind == "turn_end"]
    assert len(ends) == 2
    assert ends[0].cost_usd is not None and ends[1].cost_usd is not None
    assert ends[1].cost_usd < ends[0].cost_usd
    assert ends[1].data["result"] == "42"


def test_new_session_fixes_the_id_and_isolates_the_mcp(tmp_path: Path) -> None:
    new = ClaudeAdapter().arguments(session_spec(tmp_path), "mcp.json")
    assert "--session-id" in new and "--strict-mcp-config" in new and "bypassPermissions" in new


def test_resumed_session_uses_resume_instead_of_session_id(tmp_path: Path) -> None:
    ret = ClaudeAdapter().arguments(session_spec(tmp_path, resume_id="abc"), "mcp.json")
    assert ret[ret.index("--resume") + 1] == "abc" and "--session-id" not in ret


def test_denied_commands_become_bash_deny_rules_with_and_without_arguments(tmp_path: Path) -> None:
    args = ClaudeAdapter().arguments(session_spec(tmp_path, deny_commands=("git push", "sudo")), "mcp.json")
    deny = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert {"Bash(git push)", "Bash(git push:*)", "Bash(sudo)", "Bash(sudo:*)"} == set(deny)


def test_without_denied_commands_no_settings_are_passed(tmp_path: Path) -> None:
    assert "--settings" not in ClaudeAdapter().arguments(session_spec(tmp_path), "mcp.json")


def test_active_boundary_becomes_settings_that_keep_reads_in_the_worktree(tmp_path: Path) -> None:
    limits = Boundary(IsolationLevel.RULES, tmp_path, tmp_path / "tmp", (tmp_path / "secret",))
    args = ClaudeAdapter().arguments(replace(session_spec(tmp_path), boundary=limits), "mcp.json")
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["permissions"]["blockReadsOutsideWorkingDirectories"] is True
    assert f"Read(/{tmp_path / 'secret'}/**)" in settings["permissions"]["deny"]
