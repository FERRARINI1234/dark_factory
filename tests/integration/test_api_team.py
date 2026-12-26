"""API of the Team tab: what the agent form needs, and disabling from the UI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest

from dark_factory.api.app import create_app
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.pricing import suggested_models
from tests.support.orchestration import BuildScene, echo
from tests.support.team import DIEGO

Client = tuple[httpx.AsyncClient, Orchestrator]


@pytest.fixture
async def client(cloned_factory: FactoryStore, build_scene: BuildScene) -> AsyncIterator[Client]:
    store = cloned_factory
    store.save_factory(
        replace(store.load_factory(), available_skills=("python", "tdd"), available_mcps={"context7": {}})
    )
    store.commit("config: catalog")
    orch = build_scene(store, default=echo).orch
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        yield c, orch


async def test_factory_provides_catalogs_and_models_for_the_form(client: Client) -> None:
    c, _ = client
    f = (await c.get("/api/factory")).json()
    assert f["available_skills"] == ["python", "tdd"] and f["available_mcps"] == ["context7"]
    assert "claude-haiku-5-5" in f["suggested_models"]["claude"]
    assert f["suggested_models"]["cursor"] == ["composer-2.5"]


def test_suggested_models_include_the_factory_prices() -> None:
    suggested = suggested_models({"gpt-x": {}, "claude-new": {}})
    assert "gpt-x" in suggested["cursor"] and "claude-new" in suggested["claude"]


def test_gemini_models_are_suggested_for_antigravity_only() -> None:
    suggested = suggested_models({"gemini-new": {}})
    assert "gemini-4-hydrogen-low" in suggested["antigravity"] and "gemini-new" in suggested["antigravity"]
    assert not any(m.startswith("gemini-") for m in suggested["cursor"])


async def test_form_hires_with_a_reports_limit(client: Client) -> None:
    c, orch = client
    r = await c.post(
        "/api/agents",
        json={
            "name": "Lia",
            "title": "QA",
            "provider": "cursor",
            "model": "composer-2.5",
            "role": "python-developer",
            "manager": orch.store.load_factory().supervisor,
            "skills": ["tdd"],
            "can_hire": True,
            "max_reports": 3,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["max_reports"] == 3 and r.json()["skills"] == ["tdd"]


async def test_disabling_from_the_ui_closes_the_session_and_enabling_brings_it_back(client: Client) -> None:
    c, orch = client
    closed: list[str] = []

    async def close(uuid: str) -> None:
        closed.append(uuid)

    orch.supervisor.close = close  # type: ignore[method-assign]
    r = await c.patch(f"/api/agents/{DIEGO}", json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    assert closed == [DIEGO]
    r = await c.patch(f"/api/agents/{DIEGO}", json={"active": True})
    assert r.json()["active"] is True and closed == [DIEGO]


async def test_ui_has_the_full_form_on_the_team_tab(client: Client) -> None:
    c, _ = client
    js = (await c.get("/js/app.js")).text
    for excerpt in ('id="team-hire"', "data-edit", "data-active", 'id="e-max"', "suggested_models", "listField"):
        assert excerpt in js, excerpt
