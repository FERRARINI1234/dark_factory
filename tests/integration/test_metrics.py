"""Metrics per agent, model and provider, from the real flow (one return and one approval)."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.api.app import create_app, with_mcp
from dark_factory.cli import app
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.telemetry.index import Telemetry
from dark_factory.telemetry.metrics import Metrics, interval, report
from dark_factory.telemetry.timeline import Timeline
from tests.support.bench import Bench
from tests.support.git import commit_all
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server
from tests.support.team import DIEGO, SOFIA


def _by(key: str, lines: list[dict[str, object]]) -> dict[str, object]:
    return next(x for x in lines if x["key"] == key)


async def test_return_and_approval_give_the_exact_numbers(bench: Bench) -> None:
    b = bench
    b.f.events.listen(Timeline(b.store.runtime).write)
    telemetry = Telemetry.load(b.store.runtime)
    s = b.spec("Parser")
    t = b.task(s, "Read YAML")
    commit_all(await b.start(s, t), "read.py", "read = 1\n")
    telemetry.record_span(
        {
            "agent": DIEGO,
            "model": "claude-haiku-5-5",
            "provider": "claude",
            "spec": s,
            "task": t,
            "tokens_in": 1000,
            "tokens_out": 200,
            "cost_usd": 0.03,
            "duration_s": 120.0,
        }
    )
    await b.f.report_done(b.diego, s, t, "done")
    b.f.return_task(b.sofia, s, t, "missing test")
    await b.f.report_done(b.diego, s, t, "now with a test")
    telemetry.record_span(
        {
            "agent": DIEGO,
            "model": "claude-haiku-5-5",
            "provider": "claude",
            "spec": s,
            "task": t,
            "tokens_in": 500,
            "tokens_out": 100,
            "cost_usd": 0.01,
            "duration_s": 60.0,
        }
    )
    telemetry.record_span(
        {
            "agent": SOFIA,
            "model": "claude-opus-5-5",
            "provider": "claude",
            "tokens_in": 300,
            "tokens_out": 50,
            "cost_usd": 0.05,
            "duration_s": 30.0,
        }
    )
    await b.f.integrate_task(b.sofia, s, t)

    m = Metrics(b.store.runtime, b.store.list_agents()).compute()

    diego = _by("Diego", m["agent"])
    assert (diego["completed"], diego["returns"], diego["decisions"]) == (1, 1, 0)
    assert diego["cost_usd"] == pytest.approx(0.04) and diego["cost_per_task"] == pytest.approx(0.04)
    assert diego["minutes_per_task"] == pytest.approx(3.0) and diego["tokens"] == 1800
    sofia = _by("Sofia", m["agent"])
    assert (sofia["decisions"], sofia["approvals"], sofia["approval_rate"]) == (2, 1, 0.5)
    assert sofia["completed"] == 0 and sofia["cost_per_task"] is None
    haiku = _by("claude-haiku-5-5", m["model"])
    assert (haiku["completed"], haiku["returns"], haiku["cost_usd"]) == (1, 1, pytest.approx(0.04))
    assert _by("claude-opus-5-5", m["model"])["cost_usd"] == pytest.approx(0.05)
    claude = _by("claude", m["provider"])
    assert claude["cost_usd"] == pytest.approx(0.09) and claude["completed"] == 1

    text = report(m)
    assert "## By agent" in text and "## By model" in text and "1/2" in text

    future = datetime.now().astimezone() + timedelta(hours=1)
    empty = Metrics(b.store.runtime, b.store.list_agents()).compute(since=future)
    assert all(not lines for lines in empty.values())


def test_interval_accepts_days_hours_and_minutes() -> None:
    now = datetime(2026, 12, 24, 12, 0).astimezone()
    assert interval("7d", now) == now - timedelta(days=7)
    assert interval("24h", now) == now - timedelta(hours=24)
    assert interval(None) is None
    with pytest.raises(ValueError, match="invalid interval"):
        interval("7x")


def _owner_span(b: Bench) -> None:
    Telemetry.load(b.store.runtime).record_span(
        {
            "agent": DIEGO,
            "model": "claude-haiku-5-5",
            "provider": "claude",
            "tokens_in": 10,
            "tokens_out": 5,
            "cost_usd": 0.02,
            "duration_s": 3.0,
        }
    )


async def test_metrics_through_the_api(bench: Bench, build_scene: BuildScene) -> None:
    _owner_span(bench)
    orch = build_scene(bench.store, default=echo).orch
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        r = await c.get("/api/metrics", params={"since": "7d"})
        assert r.status_code == 200 and _by("Diego", r.json()["agent"])["cost_usd"] == pytest.approx(0.02)
        assert (await c.get("/api/metrics", params={"since": "yesterday"})).status_code == 422


async def test_metrics_through_the_admin_mcp(bench: Bench, build_scene: BuildScene) -> None:
    _owner_span(bench)
    orch = build_scene(bench.store, default=echo).orch
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_metrics", since="24h")
    assert not error and "## By model" in text and "claude-haiku-5-5" in text


def test_metrics_through_the_cli(bench: Bench) -> None:
    _owner_span(bench)
    r = CliRunner().invoke(app, ["metrics", "-f", str(bench.store.root), "--since", "7d"])
    assert r.exit_code == 0 and "Diego" in r.output and "0.0200" in r.output
    assert CliRunner().invoke(app, ["metrics", "-f", str(bench.store.root), "--since", "x"]).exit_code == 2


async def _spec_with_return(b: Bench) -> str:
    b.f.events.listen(Timeline(b.store.runtime).write)
    s = b.spec("Reader")
    t = b.task(s, "A")
    commit_all(await b.start(s, t), "a.py", "a = 1\n")
    Telemetry.load(b.store.runtime).record_span({"agent": DIEGO, "spec": s, "task": t, "cost_usd": 0.5})
    await b.f.report_done(b.diego, s, t, "done")
    b.f.return_task(b.sofia, s, t, "missing test")
    return s


async def test_timeline_through_the_api(bench: Bench, build_scene: BuildScene) -> None:
    s = await _spec_with_return(bench)
    orch = build_scene(bench.store, default=echo).orch
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        events = (await c.get(f"/api/specs/{s.lower()}/timeline")).json()
        assert [e.get("action") for e in events if e["kind"] == "task"] == [
            "created",
            "started",
            "completed",
            "returned",
        ]
        assert events[-1]["running_cost_usd"] == pytest.approx(0.5)
        assert (await c.get("/api/specs/SPEC-404/timeline")).status_code == 404


async def test_timeline_through_the_admin_mcp(bench: Bench, build_scene: BuildScene) -> None:
    s = await _spec_with_return(bench)
    orch = build_scene(bench.store, default=echo).orch
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_get_spec", spec_id=s)
    assert not error and "Timeline" in text and "returned by Sofia: missing test" in text


async def test_timeline_through_the_cli(bench: Bench) -> None:
    s = await _spec_with_return(bench)
    r = CliRunner().invoke(app, ["status", "-f", str(bench.store.root), "--spec", s, "--timeline"])
    assert r.exit_code == 0 and "US$ 0.5000" in r.output and "T-01 returned" in r.output
