"""Report through the API, on the real flow (bench): each spec's numbers match its History."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.admin.report import CSV_COLUMNS
from dark_factory.api.app import create_app, with_mcp
from dark_factory.cli import app
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.telemetry.timeline import Timeline
from tests.support.bench import Bench
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server


@pytest.fixture
async def b(bench: Bench) -> Bench:
    """SPEC-001 and SPEC-002 merged (the 2nd after one change request), SPEC-003 open."""
    bench.flow.events.listen(Timeline(bench.store.runtime).write)
    one = bench.spec("Export CSV")
    await bench.run(one, bench.task(one, "Service"), "service.py", "x = 1\n")
    await bench.f.review_pr(bench.otto, one, "approve", "ok")
    two = bench.spec("Search")
    await bench.run(two, bench.task(two, "Index"), "index.py", "i = 1\n")
    await bench.f.review_pr(bench.otto, two, "request_changes", "missing test")
    await bench.run(two, bench.task(two, "Index test"), "test_index.py", "t = 1\n")
    await bench.f.review_pr(bench.otto, two, "approve", "ok")
    bench.spec("Open")
    return bench


@pytest.fixture
def orch(b: Bench, build_scene: BuildScene) -> Orchestrator:
    return build_scene(b.store, default=echo).orch


@pytest.fixture
async def api(orch: Orchestrator) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        yield c


async def test_report_matches_the_history(api: httpx.AsyncClient) -> None:
    r = (await api.get("/api/report", params={"since": "7d"})).json()
    n = r["numbers"]
    assert n["delivered"] == 2 and n["opened"] == 3
    assert n["prs"]["merged"] == 2 and n["prs"]["closed"] == 0
    assert n["first_review"] == {"approved": 1, "reviewed": 2, "fraction": 0.5}
    assert [s["id"] for s in r["specs"]] == ["SPEC-002", "SPEC-001"]
    for s in r["specs"]:
        ln = (await api.get(f"/api/specs/{s['id']}/history")).json()["numbers"]
        assert (s["tasks"], s["commits"], s["returns"], s["reviews"]) == (
            ln["tasks"]["work"],
            ln["commits"]["current"],
            ln["returns"]["total"],
            ln["reviews"]["total"],
        )
    assert r["weeks"] and sum(x["merged"] for x in r["weeks"]) == 2
    assert sum(x["average_s"] for x in r["stages"]) <= max(s["duration_s"] for s in r["specs"]) + 1


async def test_invalid_and_past_period(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/report", params={"since": "yesterday"})).status_code == 422
    r = (await api.get("/api/report", params={"since": "2020-01-01", "until": "2020-01-31"})).json()
    assert r["numbers"]["delivered"] == 0 and r["specs"] == []


async def test_csv_and_markdown_downloads(api: httpx.AsyncClient) -> None:
    r = await api.get("/api/report.csv", params={"since": "7d"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="report.csv"' in r.headers["content-disposition"] and len(r.text.splitlines()) == 3
    r = await api.get("/api/report.md")
    assert r.headers["content-type"].startswith("text/markdown") and "## Delivered specs" in r.text


# ---------- CLI and admin MCP ----------


def test_r5_cli_report(b: Bench) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["report", "-f", str(b.store.root), "--period", "7d", "--csv"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[0].split(",") == list(CSV_COLUMNS)
    assert [x.split(",")[0] for x in lines[1:]] == ["SPEC-002", "SPEC-001"]
    r = runner.invoke(app, ["report", "-f", str(b.store.root), "--period", "all"])
    assert r.exit_code == 0 and "Specs delivered: 2" in r.output
    r = runner.invoke(app, ["report", "-f", str(b.store.root), "--json"])
    assert json.loads(r.output)["numbers"]["delivered"] == 2
    assert runner.invoke(app, ["report", "-f", str(b.store.root), "--period", "yesterday"]).exit_code == 2


async def test_mcp_admin_report(orch: Orchestrator) -> None:
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_report", period="all")
        assert not error and "# Delivery report" in text and "SPEC-001" in text
        error, _ = await call_tool(f"{root}/admin/{token_admin()}", "admin_report", period="yesterday")
        assert error


async def test_unknown_time_zone_is_422(api: httpx.AsyncClient) -> None:
    r = await api.get("/api/report", params={"since": "7d", "tz": "Mars/Olympus"})
    assert r.status_code == 422 and "unknown time zone" in r.json()["detail"]
    ok = await api.get("/api/report.csv", params={"since": "7d", "tz": "America/Sao_Paulo"})
    assert ok.status_code == 200
