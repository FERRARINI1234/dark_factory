"""OpenCode adapter (`opencode run --format json`): translating recorded streams and the session configuration."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.isolation import Boundary, IsolationLevel
from dark_factory.providers.opencode import OpenCodeAdapter, translate
from tests.support.session import session_spec

RECORDED_STREAMS = Path(__file__).parent.parent / "fixtures" / "streams"


def _translate_recorded(name: str) -> list[AdapterEvent]:
    events: list[AdapterEvent] = []
    cost = 0.0
    for line in (RECORDED_STREAMS / name).read_text().splitlines():
        new, cost = translate(json.loads(line), cost)
        events += new
    return events


def test_recorded_turn_with_a_tool_adds_up_the_step_costs_in_a_single_turn_end() -> None:
    events = _translate_recorded("opencode_simple.jsonl")

    kinds = [e.kind for e in events]
    assert kinds == ["session", "text", "tool", "usage", "session", "text", "usage", "turn_end"]
    end = events[-1]
    assert end.cost_usd is not None and abs(end.cost_usd - (0.002297525 + 0.000231615)) < 1e-9
    assert end.data["session_id"] == events[0].data["session_id"]
    assert events[2].data == {"name": "glob", "input": {"pattern": "*"}}
    assert events[3].context == 4 + 17829 and events[3].tokens_out == 137


def test_resumed_turn_stays_in_the_same_session_and_the_cost_restarts() -> None:
    events = _translate_recorded("opencode_multiturn.jsonl")

    ends = [e for e in events if e.kind == "turn_end"]
    assert len(ends) == 2
    assert ends[0].data["session_id"] == ends[1].data["session_id"]
    assert ends[0].cost_usd is not None and ends[1].cost_usd is not None
    assert ends[0].cost_usd == pytest.approx(0.00026695 + 0.000247455)  # the two steps of the 1st turn
    assert ends[1].cost_usd == pytest.approx(0.00020171)  # the 2nd turn starts from zero
    assert any("blocked" in str(e.data.get("text")) for e in events if e.kind == "text")


def test_opencode_error_becomes_an_error_event_with_the_message() -> None:
    event = {"type": "error", "error": {"name": "APIError", "data": {"message": "Update OpenCode"}}}
    events, _ = translate(event, 0.0)
    assert [(e.kind, e.data) for e in events] == [("error", {"message": "Update OpenCode"})]


def test_resume_uses_session_and_never_asks_for_permission(tmp_path: Path) -> None:
    a = OpenCodeAdapter()
    a._session_id = "ses_1"
    args = a.arguments(session_spec(tmp_path), "hi")
    assert args[-4:] == ["--session", "ses_1", "--", "hi"] and "--dangerously-skip-permissions" in args


def test_session_configuration_has_context_mcp_and_denied_commands(tmp_path: Path) -> None:
    spec = session_spec(tmp_path, deny_commands=("git push",))
    a = OpenCodeAdapter()
    a.prepare(spec)

    config = json.loads((spec.dir_runtime / "opencode.json").read_text())
    assert config["instructions"] == [str(spec.context_md)]
    assert config["mcp"]["dark-factory"] == {"type": "remote", "url": "http://127.0.0.1:1/mcp/tok", "enabled": True}
    assert config["permission"]["bash"] == {"*": "allow", "git push": "deny", "git push *": "deny"}
    assert "read" not in config["permission"]  # level none: only the denied commands
    assert a.env(spec) == {"OPENCODE_CONFIG": str(spec.dir_runtime / "opencode.json")}


def test_rules_level_denies_paths_relative_to_the_root_and_what_is_outside_it(tmp_path: Path) -> None:
    factory = tmp_path / "fac"
    work = factory / "worktrees" / "ana"
    work.mkdir(parents=True)
    boundary = Boundary(IsolationLevel.RULES, work, tmp_path / "tmp", (factory / "specs", tmp_path / "home" / ".ssh"))

    permissions = boundary.opencode_permissions((), factory)

    assert permissions["read"]["specs"] == permissions["read"]["specs/*"] == "deny"
    assert permissions["read"][".env*"] == "deny" and permissions["edit"] == permissions["read"]
    assert not any(".ssh" in key for key in permissions["read"])  # outside the root: external_directory
    assert permissions["external_directory"] == "deny"


def test_configuration_uses_the_git_root_above_the_session_folder(tmp_path: Path) -> None:
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    work = tmp_path / "worktrees" / "ana"
    work.mkdir(parents=True)
    spec = replace(
        session_spec(work),
        boundary=Boundary(IsolationLevel.RULES, work, tmp_path / "tmp", (tmp_path / "specs",)),
    )
    config = OpenCodeAdapter().configuration(spec)
    assert config["permission"]["read"]["specs/*"] == "deny"
