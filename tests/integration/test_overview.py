"""Factory overview: `dark-factory status` (without the serve) and the read tools of the admin MCP."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.admin.overview import Live, overview, spec_detail
from dark_factory.api.app import with_mcp
from dark_factory.cli import app
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.orchestrator.session_state import SessionStates
from tests.support.bench import Bench
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server


@pytest.fixture
async def b(bench: Bench) -> Bench:
    """A spec with T-01 integrated and T-02 in progress with Diego."""
    s = bench.spec("Export trace")
    await bench.run(s, bench.task(s, "Endpoint"), "trace.py", "x = 1\n")
    t2 = bench.task(s, "Endpoint test")
    await bench.f.start_task(bench.diego, s, t2)
    return bench


def test_overview_when_not_running_shows_team_specs_and_stuck(b: Bench) -> None:
    SessionStates(b.store.runtime).update(b.otto.uuid, stuck=True, reason="turn without answer")
    text = overview(b.store)
    assert "not running" in text
    assert "Diego" in text and "SPEC-001/T-02 Endpoint test" in text
    assert "STUCK: turn without answer" in text
    assert "SPEC-001 Export trace · " in text and "· doing 1 done 1" in text


def test_live_overview_shows_pause_spending_and_status(b: Bench) -> None:
    live = Live(paused=True, reason="budget reached", total_cost_usd=1.5, agents={b.diego.uuid: {"status": "working"}})
    text = overview(b.store, live)
    assert "paused (budget reached) · spent US$ 1.50" in text
    assert "working · SPEC-001/T-02" in text


def test_spec_detail_lists_tasks_with_assignee_and_commit(b: Bench) -> None:
    text = spec_detail(b.store, "SPEC-001")
    assert "T-01 [done] Endpoint · Diego · commit" in text
    assert "T-02 [doing] Endpoint test · Diego" in text


def test_cli_status_works_without_the_serve(b: Bench) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["status", "-f", str(b.store.root)])
    assert r.exit_code == 0 and "not running" in r.output and "SPEC-001" in r.output
    r = runner.invoke(app, ["status", "-f", str(b.store.root), "--spec", "spec-001"])
    assert r.exit_code == 0 and "T-02 [doing]" in r.output
    r = runner.invoke(app, ["status", "-f", str(b.store.root), "--spec", "SPEC-999"])
    assert r.exit_code == 1


async def test_mcp_admin_status_spec_and_message(b: Bench, build_scene: BuildScene) -> None:
    orch = build_scene(b.store, default=echo).orch
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        url = f"{root}/admin/{token_admin()}"
        error, text = await call_tool(url, "admin_status")
        assert not error and "running" in text and "SPEC-001" in text
        error, text = await call_tool(url, "admin_get_spec", spec_id="spec-001")
        assert not error and "T-02 [doing]" in text
        error, text = await call_tool(url, "admin_get_spec", spec_id="SPEC-404")
        assert error and "SPEC-404" in text
        error, text = await call_tool(url, "admin_message_agent", agent="diego", text="prioritize the test")
        assert not error and "Diego" in text
    assert any("prioritize the test" in m.text for m in orch.mailbox.history(b.diego.uuid))
