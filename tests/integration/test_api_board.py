"""Task board through the API (`/api/board` and the task detail): real bench data, in-process app."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from typer.testing import CliRunner

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.api.app import create_app, with_mcp
from dark_factory.cli import app
from dark_factory.domain.models import SpecStatus
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.orchestrator.processes import ServeRecord
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.telemetry.timeline import Timeline
from tests.support.bench import Bench
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server


@pytest.fixture
async def b(bench: Bench) -> Bench:
    """SPEC-001 with T-01 integrated and T-02 in progress with Diego; the timeline is recorded."""
    bench.flow.events.listen(Timeline(bench.store.runtime).write)
    s = bench.spec("Export <trace>")
    await bench.run(s, bench.task(s, "Endpoint"), "trace.py", "x = 1\n")
    await bench.start(s, bench.task(s, "Endpoint test"))
    bench.task(s, "Document", assignee="Otto")
    return bench


@pytest.fixture
def orch(b: Bench, build_scene: BuildScene) -> Orchestrator:
    return build_scene(b.store, default=echo).orch


@pytest.fixture
async def api(orch: Orchestrator) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        yield c


async def test_board_shows_tasks_by_column(api: httpx.AsyncClient) -> None:
    q = (await api.get("/api/board")).json()
    by_column = {c["status"]: [(k["task"], k["title"]) for k in c["cards"]] for c in q["columns"]}
    assert by_column == {
        "todo": [("T-03", "Document")],
        "doing": [("T-02", "Endpoint test")],
        "blocked": [],
        "done": [("T-01", "Endpoint")],
    }
    assert [c["label"] for c in q["columns"]] == ["To do", "In progress", "Blocked", "Done"]
    assert [(s["id"], s["title"]) for s in q["specs"]] == [("SPEC-001", "Export <trace>")]
    assert q["limits"] == {"elapsed_s": 7200, "blocked_s": 14400}


async def test_card_in_progress_has_assignee_and_since_from_the_timeline(api: httpx.AsyncClient) -> None:
    q = (await api.get("/api/board")).json()
    (doing,) = next(c["cards"] for c in q["columns"] if c["status"] == "doing")
    assert doing["assignee"]["name"] == "Diego" and doing["since"] is not None
    assert doing["stalled"] is False and doing["checks_running"] is None


async def test_running_checks_appear_and_disappear_with_the_events(api: httpx.AsyncClient, orch: Orchestrator) -> None:
    orch.events.publish("checks_started", spec="SPEC-001", task="T-02", label="integration-T-02")
    q = (await api.get("/api/board")).json()
    (doing,) = next(c["cards"] for c in q["columns"] if c["status"] == "doing")
    assert doing["checks_running"] == "integration-T-02"
    orch.events.publish("checks", spec="SPEC-001", task="T-02", label="integration-T-02", ok=True)
    q = (await api.get("/api/board")).json()
    (doing,) = next(c["cards"] for c in q["columns"] if c["status"] == "doing")
    assert doing["checks_running"] is None


async def test_checks_start_is_not_on_the_timeline(api: httpx.AsyncClient, orch: Orchestrator) -> None:
    orch.events.publish("checks_started", spec="SPEC-001", task="T-02", label="integration-T-02")
    line = (await api.get("/api/specs/SPEC-001/timeline")).json()
    assert all(ev["kind"] != "checks_started" for ev in line)


async def test_task_detail_has_body_and_history(api: httpx.AsyncClient, orch: Orchestrator) -> None:
    r = await api.get("/api/specs/spec-001/tasks/t-01")
    assert r.status_code == 200
    d = r.json()
    assert d["task"] == "T-01" and d["status"] == "done" and d["commit"]
    assert d["body"] and d["body"] == orch.store.get_task("SPEC-001", "T-01").body
    texts = [e["text"] for e in d["events"]]
    assert any("T-01 created" in t for t in texts) and any("T-01 integrated" in t for t in texts)
    assert all("T-02" not in t for t in texts)


@pytest.mark.parametrize("path", ["/api/specs/SPEC-404/tasks/T-01", "/api/specs/SPEC-001/tasks/T-99"])
async def test_missing_task_detail_is_404(api: httpx.AsyncClient, path: str) -> None:
    assert (await api.get(path)).status_code == 404


# ---------- CLI and admin MCP (K5) ----------


def test_cli_board_when_not_running_reads_the_files(b: Bench) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["board", "-f", str(b.store.root)])
    assert r.exit_code == 0, r.output
    assert "In progress (1)" in r.output and "SPEC-001/T-02 Endpoint test · Diego (claude)" in r.output
    assert "checks running" not in r.output
    r = runner.invoke(app, ["board", "-f", str(b.store.root), "--in-progress"])
    assert "To do" not in r.output and "In progress (1)" in r.output
    r = runner.invoke(app, ["board", "-f", str(b.store.root), "--json"])
    assert [c["status"] for c in json.loads(r.output)["columns"]] == ["todo", "doing", "blocked", "done"]


async def test_cli_board_with_serve_running_shows_the_running_checks(b: Bench, orch: Orchestrator) -> None:
    orch.events.publish("checks_started", spec="SPEC-001", task="T-02", label="integration-T-02")
    async with running_server(create_app(orch)) as url:
        ServeRecord(b.store.runtime).register(int(url.rsplit(":", 1)[1]))
        r = await asyncio.to_thread(CliRunner().invoke, app, ["board", "-f", str(b.store.root)])
    assert r.exit_code == 0, r.output
    assert "checks running (integration-T-02)" in r.output


async def test_mcp_admin_board(orch: Orchestrator) -> None:
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_board")
        assert not error and "Board · 1 open specs · 3 tasks" in text and "Done (1)" in text
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_board", in_progress_only=True)
        assert not error and "Done" not in text


async def test_drawer_opens_a_task_of_an_already_merged_spec(b: Bench, api: httpx.AsyncClient) -> None:
    """The board drops the closed spec, but an old click on its card must not return 500."""
    s = b.store.get_spec("SPEC-001")
    b.store.save_spec(replace(s, status=SpecStatus.MERGED))
    r = await api.get("/api/specs/SPEC-001/tasks/T-01")
    assert r.status_code == 200 and r.json()["status"] == "done"


async def test_cli_board_with_an_old_serve_falls_back_to_the_files(b: Bench) -> None:
    """A serve from a previous version, without /api/board, answers 404: the CLI reads the files instead of failing."""
    empty = FastAPI()
    async with running_server(empty) as url:
        ServeRecord(b.store.runtime).register(int(url.rsplit(":", 1)[1]))
        r = await asyncio.to_thread(CliRunner().invoke, app, ["board", "-f", str(b.store.root)])
    assert r.exit_code == 0, r.output
    assert "In progress (1)" in r.output
