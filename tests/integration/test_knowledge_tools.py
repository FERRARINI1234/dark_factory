"""Knowledge through the factory MCP: an agent saves, links and queries; old factories migrate on their own."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace

import pytest

from dark_factory.git_svc.integration import Integration
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens, app_mcp, create_mcp_server
from dark_factory.mcp_server.tools import FactoryTools, Refusal
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore
from dark_factory.store.frontmatter_io import read_md
from tests.support.doubles import InMemoryMail, NullFlow
from tests.support.git import git
from tests.support.knowledge import note
from tests.support.orchestration import BuildScene, echo, request
from tests.support.server import call_tool, running_server
from tests.support.team import DIEGO, SOFIA


@pytest.fixture
async def url_diego(factory: FactoryStore) -> AsyncIterator[str]:
    wt = Worktrees(factory.root)
    tools = FactoryTools(factory, wt, Integration(wt), InMemoryMail(), NullFlow(), EventBus())
    tokens = Tokens()
    _, app = app_mcp(create_mcp_server(tools, tokens))
    async with running_server(app) as base:
        yield f"{base}/mcp/{tokens.emit(DIEGO)}"


async def test_agent_saves_links_and_finds_through_context(url_diego: str, factory: FactoryStore) -> None:
    error, text = await call_tool(
        url_diego, "knowledge_save", kind="entity", title="Order", description="A sale with items."
    )
    assert not error and "business/entities/order" in text
    error, text = await call_tool(
        url_diego,
        "knowledge_save",
        kind="rule",
        title="Free shipping",
        description="Orders above $300 pay no shipping.",
        relations=["applies_to [[order]]"],
        sources=["spec:SPEC-001"],
    )
    assert not error, text
    assert "knowledge: create business/rules/free-shipping (Diego)" in git(factory.root, "log", "--format=%s", "-1")

    error, text = await call_tool(url_diego, "knowledge_context", topic="order shipping")
    assert not error and "Free shipping" in text and "applies_to → `business/entities/order`" in text

    error, text = await call_tool(url_diego, "knowledge_path", source="free-shipping", target="order")
    assert not error and "applies_to" in text


async def test_invalid_save_comes_back_as_an_error_with_the_reason(url_diego: str) -> None:
    error, text = await call_tool(
        url_diego, "knowledge_save", kind="rule", title="X", description="d", relations=["uses ghost"]
    )
    assert error and "'ghost' is not in knowledge" in text


async def test_missing_node_suggests_similar_ones(url_diego: str) -> None:
    await call_tool(url_diego, "knowledge_save", kind="entity", title="Customer", description="Who buys.")
    error, text = await call_tool(url_diego, "knowledge_read", node="customers registration")
    assert error and "Maybe: business/entities/customer" in text


async def test_old_factory_migrates_adr_notes_and_knowledgebase_on_start(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    root = factory.root
    (root / "knowledge" / "MAP.md").unlink()
    for folder, file, text in [
        ("adr", "ADR-0001-uv.md", "---\nnumber: 1\n---\n# Use uv\n"),
        ("notes", "2026-01-01-note.md", "# Note\n"),
        ("knowledgebase", "testing.md", "# Testing\n"),
    ]:
        (root / folder).mkdir()
        (root / folder / file).write_text(text)
    factory.commit("old layout")

    build_scene(factory, default=echo)

    assert not (root / "adr").exists() and not (root / "notes").exists() and not (root / "knowledgebase").exists()
    meta, _ = read_md(root / "knowledge" / "architecture" / "decisions" / "ADR-0001-uv.md")
    assert meta["kind"] == "decision" and meta["number"] == 1
    assert (root / "knowledge" / "notes" / "testing.md").exists() and (root / "knowledge" / "MAP.md").exists()
    assert git(root, "log", "--format=%s", "-1").startswith("knowledge: move adr/")


async def test_manager_assigns_builtin_skill_even_with_a_closed_skill_catalog(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    factory.save_factory(replace(factory.load_factory(), available_skills=("python",)))
    factory.commit("closed skill catalog")
    orch = build_scene(factory, default=echo).orch
    sofia = factory.get_agent(SOFIA)
    orch.tools.assign_skills(sofia, "Diego", skills=["knowledge-curate"])
    assert factory.get_agent(DIEGO).skills == ("knowledge-curate",)
    with pytest.raises(Refusal, match="gardening"):
        orch.tools.assign_skills(sofia, "Diego", skills=["gardening"])


async def test_agent_session_carries_the_knowledge_map(factory: FactoryStore, build_scene: BuildScene) -> None:
    note(factory.root, "MAP", "# Map\n\nSales with free shipping above 300.", kind="map")
    factory.commit("map")
    scene = build_scene(factory, default=echo)
    request(scene.orch, "Request: x")
    await scene.wait_quiet()
    context = scene.specification("Sofia").context_md.read_text()
    assert "# Knowledge map" in context and "free shipping above 300" in context
