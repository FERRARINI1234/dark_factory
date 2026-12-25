"""The UI's HTTP API (`/api/...`), the static UI itself and the single server that joins API, MCP and SSE.

Almost every test uses the in-process ASGI app (`httpx.ASGITransport`); only the single-server ones start a real
uvicorn.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
from mcp import Client

from dark_factory.api.app import create_app, with_mcp
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, Scene, echo
from tests.support.server import running_server
from tests.support.team import DIEGO, SOFIA

LIA = {
    "name": "Lia",
    "title": "QA",
    "provider": "claude",
    "model": "claude-haiku-5-5",
    "role": "python-developer",
    "manager": SOFIA,
}


@pytest.fixture
def scene(cloned_factory: FactoryStore, build_scene: BuildScene) -> Scene:
    """Orchestrator where every agent answers "<name> received"."""
    return build_scene(cloned_factory, default=echo)


@pytest.fixture
async def api(scene: Scene) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client talking to the `scene` app in process."""
    transport = httpx.ASGITransport(app=create_app(scene.orch))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


# ---------- factory and agents ----------


async def test_factory_reports_the_supervisor(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/factory")).json()["supervisor"] == SOFIA


async def test_lists_the_team_agents(api: httpx.AsyncClient) -> None:
    assert {p["name"] for p in (await api.get("/api/agents")).json()} == {"Sofia", "Diego", "Otto"}


async def test_hires_an_agent_edits_it_and_shows_its_files(api: httpx.AsyncClient) -> None:
    r = await api.post("/api/agents", json=LIA)
    assert r.status_code == 201, r.text
    lia = r.json()["uuid"]
    r = await api.patch(f"/api/agents/{lia}", json={"context_window_max": 60000, "skills": ["pytest"]})
    assert r.json()["context_window_max"] == 60000
    assert "AGENT.md" in (await api.get(f"/api/agents/{lia}")).json()["files"]


async def test_hiring_an_agent_without_required_fields_is_422(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/agents", json={"name": "X"})).status_code == 422


async def test_resuming_a_stuck_agent_unsticks_it(api: httpx.AsyncClient, scene: Scene) -> None:
    scene.orch.supervisor._mark_stuck(DIEGO, "test_case")
    assert (await api.get(f"/api/agents/{DIEGO}")).json()["state"]["status"] == "stuck"
    r = await api.post(f"/api/agents/{DIEGO}/resume")
    assert r.status_code == 202 and not scene.orch.supervisor.stuck(DIEGO)


async def test_resuming_a_missing_agent_is_404(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/agents/missing/resume")).status_code == 404


# ---------- roles ----------


async def test_lists_roles_with_the_agents_that_use_each_one(api: httpx.AsyncClient) -> None:
    by_name = {a["name"]: a for a in (await api.get("/api/roles")).json()}
    assert set(by_name["python-developer"]["used_by"]) == {"Sofia", "Diego", "Otto"}
    assert by_name["librarian"]["used_by"] == []


async def test_editing_the_role_text_persists(api: httpx.AsyncClient) -> None:
    text = (await api.get("/api/roles/python-developer")).json()["text"]
    r = await api.put("/api/roles/python-developer", json={"text": text.rstrip() + "\nUse TDD.\n"})
    assert r.status_code == 200
    assert "Use TDD." in (await api.get("/api/roles/python-developer")).json()["text"]


async def test_duplicating_a_role_creates_a_copy_with_the_suffix(api: httpx.AsyncClient) -> None:
    r = await api.post("/api/roles/python-developer/duplicate", json={"suffix": "Diego"})
    assert r.json()["name"] == "python-developer-diego"


# ---------- requests and chat ----------


async def test_request_with_an_unknown_priority_is_refused(api: httpx.AsyncClient) -> None:
    r = await api.post("/api/requests", json={"title": "Parser", "text": "read YAML", "priority": "urgent"})
    assert r.status_code == 422


async def test_request_reaches_the_supervisor_and_shows_in_her_chat(api: httpx.AsyncClient, scene: Scene) -> None:
    r = await api.post("/api/requests", json={"title": "Parser", "text": "read YAML"})
    assert r.status_code == 201 and r.json()["delivered"] == 1
    await scene.wait_quiet()
    conversation = (await api.get(f"/api/agents/{SOFIA}/chat")).json()
    assert "Parser" in conversation[0]["text"] and "read YAML" in conversation[0]["text"]
    assert conversation[-1]["text"] == "Sofia received"


async def test_chat_message_wakes_the_agent_and_the_answer_shows(api: httpx.AsyncClient, scene: Scene) -> None:
    await api.post(f"/api/agents/{DIEGO}/chat", json={"text": "hi Diego"})
    await scene.wait_quiet()
    assert (await api.get(f"/api/agents/{DIEGO}/chat")).json()[-1]["text"] == "Diego received"


# ---------- files and specs ----------


async def test_file_tree_shows_the_state_and_hides_the_clone(api: httpx.AsyncClient) -> None:
    names = {i["name"] for i in (await api.get("/api/files")).json()}
    assert {"agents", "specs", "roles", "FACTORY.md"} <= names and "repo" not in names


async def test_reads_a_factory_file(api: httpx.AsyncClient) -> None:
    assert "name:" in (await api.get("/api/file", params={"path": "FACTORY.md"})).json()["content"]


async def test_path_outside_the_factory_is_refused(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/file", params={"path": "../../etc/passwd"})).status_code == 400


async def test_specs_start_empty(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/specs")).json() == []


async def test_specs_include_the_status_of_each_task(api: httpx.AsyncClient, scene: Scene) -> None:
    f, sofia = scene.orch.tools, scene.orch.store.get_agent(SOFIA)
    f.create_spec(sofia, "Parser", "d", "o", "p")
    f.create_task(sofia, "SPEC-001", "Read", "d", "p", assignee="Diego")
    assert (await api.get("/api/specs")).json()[0]["tasks"][0]["status"] == "todo"


# ---------- UI ----------


async def test_ui_and_its_assets_are_served(api: httpx.AsyncClient) -> None:
    html = (await api.get("/")).text
    assert "dark_factory" in html and "js/app.js" in html
    assert (await api.get("/css/app.css")).status_code == 200


async def test_ui_js_escapes_html_and_subscribes_to_sse(api: httpx.AsyncClient) -> None:
    """`esc` protects the UI from content coming from agents; `EventSource` keeps the screen live."""
    js = (await api.get("/js/app.js")).text
    assert "const esc" in js and "EventSource" in js


# ---------- single server (real uvicorn) ----------


async def test_single_server_serves_the_agents_mcp(scene: Scene) -> None:
    orch = scene.orch
    async with (
        running_server(with_mcp(orch, create_mcp_server(orch.tools, orch.tokens))) as base,
        Client(f"{base}/mcp/{orch.tokens.emit(SOFIA)}") as mcp,
    ):
        assert not (await mcp.call_tool("get_my_team", {})).is_error


async def test_single_server_publishes_the_pause_on_sse(scene: Scene) -> None:
    orch = scene.orch
    async with (
        running_server(with_mcp(orch, create_mcp_server(orch.tools, orch.tokens))) as base,
        httpx.AsyncClient(base_url=base, timeout=5) as c,
        c.stream("GET", "/api/events") as flow,
    ):
        # SSE only receives what is published after subscribing; wait for the subscription to exist.
        await scene.until(lambda: bool(orch.events._subscribers))
        await c.post("/api/pause")
        first: dict[str, object] | None = None
        async with asyncio.timeout(5):
            async for line in flow.aiter_lines():
                if line.startswith("data:"):
                    first = json.loads(line[5:])
                    break
    assert first is not None and first["paused"] is True


# ---------- knowledge ----------


async def test_knowledge_graph_node_search_and_gaps(api: httpx.AsyncClient, scene: Scene) -> None:
    from tests.support.knowledge import note

    root = scene.orch.store.root
    note(root, "business/entities/order", "# Order", kind="entity", description="A sale.")
    note(root, "business/rules/shipping", "Free above 300.\n\n## Relations\n- applies_to [[order]]", kind="rule")

    graph = (await api.get("/api/knowledge/graph", params={"region": "knowledge"})).json()
    assert {n["id"] for n in graph["nodes"]} >= {"MAP", "business/entities/order", "business/rules/shipping"}
    assert {
        "source": "business/rules/shipping",
        "kind": "applies_to",
        "destination": "business/entities/order",
    } in graph["edges"]
    assert all(n["region"] == "knowledge" for n in graph["nodes"])

    node = (await api.get("/api/knowledge/node", params={"id": "order"})).json()
    assert node["id"] == "business/entities/order" and node["incoming"][0]["id"] == "business/rules/shipping"
    assert (await api.get("/api/knowledge/node", params={"id": "ghost"})).status_code == 404

    findings = (await api.get("/api/knowledge/search", params={"q": "free"})).json()
    assert findings[0]["id"] == "business/rules/shipping"

    gaps = (await api.get("/api/knowledge/gaps")).json()
    assert gaps["clean"] and gaps["orphans"] == []
    note(root, "patterns/loose", "# Loose", kind="pattern", description="Nobody links to it.")
    assert (await api.get("/api/knowledge/gaps")).json()["orphans"] == ["`patterns/loose`"]


async def test_knowledge_tab_is_served(api: httpx.AsyncClient) -> None:
    assert 'data-r="knowledge"' in (await api.get("/")).text
    assert "export async function knowledgeScreen" in (await api.get("/js/knowledge.js")).text
