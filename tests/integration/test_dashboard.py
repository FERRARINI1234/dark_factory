"""Dashboard of several factories: running (through the serve API) and not running (from the files), with totals."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from typer.testing import CliRunner

from dark_factory.admin.dashboard import create_dashboard_app, set_summary, table
from dark_factory.cli import app
from dark_factory.domain.models import Spec, SpecStatus
from dark_factory.orchestrator.processes import ServeRecord
from dark_factory.store.factory_store import FactoryStore, now
from tests.support.projects import factory_quickstart
from tests.support.server import running_server


@pytest.fixture(autouse=True)
def fake_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test process plays the registered serve (the dashboard checks that the pid belongs to a serve)."""
    monkeypatch.setattr("dark_factory.orchestrator.processes._is_serve", lambda _pid: True)


async def _factory(tmp_path: Path, name: str) -> FactoryStore:
    return await factory_quickstart(tmp_path, name)


def _closed_port() -> int:
    """A port the system just released: nobody listens on it."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _spec(store: FactoryStore, title: str, status: SpecStatus, **fields: Any) -> str:
    spec_id = store.next_spec_id()
    store.save_spec(
        Spec(spec_id, title, status, None, None, now(), FactoryStore.folder_for_spec(spec_id, title), **fields)
    )
    return spec_id


def _api(paused: bool, cost: float, agents: list[dict[str, Any]]) -> FastAPI:
    api = FastAPI()
    api.get("/api/factory")(
        lambda: {
            "paused": paused,
            "reason": "limit_usd" if paused else None,
            "total_cost_usd": cost,
            "budget_usd": 20,
        }
    )
    api.get("/api/agents")(lambda: agents)
    return api


async def test_two_running_and_one_stopped_with_totals(tmp_path: Path) -> None:
    alfa, beta, gama = [await _factory(tmp_path, n) for n in ("Alfa", "Beta", "Gama")]
    waiting = _spec(alfa, "Report", SpecStatus.AWAITING_OWNER)
    _spec(alfa, "Old", SpecStatus.ARCHIVED)
    blocked = _spec(beta, "Expensive", SpecStatus.IN_PROGRESS, budget_blocked=True)
    stuck = [{"name": "Ana", "state": {"status": "stuck"}}, {"name": "Rui", "state": {"status": "idle"}}]

    async with (
        running_server(_api(False, 1.5, stuck)) as url_alfa,
        running_server(_api(True, 2.25, [])) as url_beta,
    ):
        ServeRecord(alfa.runtime).register(int(url_alfa.rsplit(":", 1)[1]))
        ServeRecord(beta.runtime).register(int(url_beta.rsplit(":", 1)[1]))
        data = await asyncio.to_thread(set_summary, [alfa, beta, gama])

    by_name = {f["name"]: f for f in data["factories"]}
    assert by_name["Alfa"]["situation"] == "running" and by_name["Alfa"]["url"] == url_alfa
    assert by_name["Alfa"]["awaiting_owner"] == [waiting] and by_name["Alfa"]["open_specs"] == 1
    assert by_name["Alfa"]["stuck"] == ["Ana"]
    assert by_name["Beta"]["situation"] == "paused" and by_name["Beta"]["budget_blocked"] == [blocked]
    assert by_name["Gama"]["situation"] == "stopped" and by_name["Gama"]["url"] is None
    assert data["total"] == {"cost_usd": 3.75, "open_specs": 2, "awaiting_owner": 1, "stuck": 1, "running": 2}
    text = table(data)
    assert f"awaiting owner: {waiting}" in text and "Total: 3 factories (2 running)" in text


async def test_registered_serve_that_does_not_answer_shows_no_response(tmp_path: Path) -> None:
    alfa = await _factory(tmp_path, "Alfa")
    ServeRecord(alfa.runtime).register(_closed_port())
    data = await asyncio.to_thread(set_summary, [alfa])
    assert data["factories"][0]["situation"] == "no response"


async def test_serve_that_does_not_answer_in_time_shows_no_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alfa = await _factory(tmp_path, "Alfa")
    slow = FastAPI()

    @slow.get("/api/factory")
    async def slow_factory() -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    monkeypatch.setattr("dark_factory.admin.dashboard.DEADLINE_S", 0.1)
    async with running_server(slow) as url:
        ServeRecord(alfa.runtime).register(int(url.rsplit(":", 1)[1]))
        data = await asyncio.to_thread(set_summary, [alfa])
    assert data["factories"][0]["situation"] == "no response"


async def test_dashboard_page_and_api(tmp_path: Path) -> None:
    await _factory(tmp_path, "Alfa")
    async with running_server(create_dashboard_app()) as url:
        import httpx

        async with httpx.AsyncClient() as c:
            page = (await c.get(url)).text
            data = (await c.get(f"{url}/api/dashboard")).json()
    assert "dashboard of the factories" in page
    assert [f["name"] for f in data["factories"]] == ["Alfa"]


async def test_status_without_factory_and_several_registered_shows_the_table(tmp_path: Path) -> None:
    for name in ("Alfa", "Beta"):
        await _factory(tmp_path, name)
    r = await asyncio.to_thread(CliRunner().invoke, app, ["status"])
    assert r.exit_code == 0 and "- Alfa · stopped" in r.output and "Total: 2 factories (0 running)" in r.output
