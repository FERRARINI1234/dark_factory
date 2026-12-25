"""Skills and MCPs a manager assigns to their team, and how they reach each agent's session."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.mcp_server.tools import Refusal
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, Scene, echo, message_to, request
from tests.support.team import DIEGO, OTTO, RAFA, SOFIA, agent

CATALOG = {
    "context7": {"type": "http", "url": "https://mcp.context7.com/mcp"},
    "exa": {"type": "http", "url": "https://mcp.exa.ai/mcp"},
}


@pytest.fixture
def scene(cloned_factory: FactoryStore, build_scene: BuildScene) -> Scene:
    f = cloned_factory.load_factory()
    cloned_factory.save_factory(replace(f, available_mcps=CATALOG, available_skills=("python", "tdd", "sql")))
    return build_scene(cloned_factory, default=echo)


@pytest.fixture
def orch(scene: Scene) -> Orchestrator:
    return scene.orch


async def test_manager_adds_skills_and_mcps_and_the_agent_is_told(orch: Orchestrator) -> None:
    text = orch.tools.assign_skills(orch.store.get_agent(SOFIA), "Diego", skills=["python", "tdd"], mcps=["context7"])
    assert "context7" in text
    diego = orch.store.get_agent(DIEGO)
    assert diego.skills == ("python", "tdd") and diego.mcps == ("context7",)
    assert "context7" in orch.mailbox.pending_ones(DIEGO)[-1].text


async def test_remove_mode_takes_away_only_what_was_asked(orch: Orchestrator) -> None:
    f, sofia = orch.tools, orch.store.get_agent(SOFIA)
    f.assign_skills(sofia, "Diego", skills=["python", "tdd"])
    f.assign_skills(sofia, "Diego", skills=["tdd"], mode="remove")
    assert orch.store.get_agent(DIEGO).skills == ("python",)


async def test_replace_mode_swaps_the_whole_list(orch: Orchestrator) -> None:
    f, sofia = orch.tools, orch.store.get_agent(SOFIA)
    f.assign_skills(sofia, "Diego", mcps=["context7"])
    f.assign_skills(sofia, "Diego", mcps=["exa"], mode="replace")
    assert orch.store.get_agent(DIEGO).mcps == ("exa",)


async def test_get_my_team_shows_the_skills_and_the_catalog(orch: Orchestrator) -> None:
    f, sofia = orch.tools, orch.store.get_agent(SOFIA)
    f.assign_skills(sofia, "Diego", skills=["python"])
    team = f.get_my_team(sofia)
    assert "skills: python" in team and "Factory catalog" in team


@pytest.mark.parametrize(
    ("manager", "target", "skills", "mcps", "reason"),
    [
        (DIEGO, "Otto", ["python"], None, "not below you"),
        (SOFIA, "Diego", None, ["github"], "MCPs not in the factory catalog"),
        (SOFIA, "Diego", ["cobol"], None, "Skills not in the factory catalog"),
    ],
    ids=["outside-own-team", "mcp-outside-catalog", "skill-outside-catalog"],
)
async def test_assignment_refused(
    orch: Orchestrator, manager: str, target: str, skills: list[str] | None, mcps: list[str] | None, reason: str
) -> None:
    with pytest.raises(Refusal, match=reason):
        orch.tools.assign_skills(orch.store.get_agent(manager), target, skills=skills, mcps=mcps)


async def test_manager_reaches_the_whole_subtree_and_a_peer_does_not(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    """Rafa reports to Diego, who reports to Sofia: Sofia can assign to Rafa; Otto, Diego's peer, cannot."""
    store = factory
    store.save_agent(agent("Rafa", RAFA, DIEGO))
    o = build_scene(store, default=echo).orch
    o.tools.assign_skills(store.get_agent(SOFIA), "Rafa", skills=["sql"])
    assert store.get_agent(RAFA).skills == ("sql",)
    with pytest.raises(Refusal):
        o.tools.assign_skills(store.get_agent(OTTO), "Rafa", skills=["sql"])


async def test_assigned_catalog_mcps_reach_the_session_and_unknown_ones_do_not(scene: Scene) -> None:
    orch = scene.orch
    orch.tools.assign_skills(orch.store.get_agent(SOFIA), "Diego", mcps=["context7"])
    orch.store.save_agent(replace(orch.store.get_agent(SOFIA), mcps=("exa", "unknown")))
    request(orch, "Request: x")
    await scene.wait_quiet()
    assert set(scene.specification("Sofia").mcp_servers) == {"exa", "dark-factory"}
    assert scene.specification("Diego").mcp_servers["context7"] == CATALOG["context7"]


async def test_manager_sets_the_personality_of_a_report_and_it_reaches_the_prompt(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    scene = build_scene(factory, default=echo)
    f = scene.orch.tools
    f.set_personality(factory.get_agent(SOFIA), "Diego", "Tone: patient. Collaboration: asks early.")
    assert factory.get_agent(DIEGO).personality == "Tone: patient. Collaboration: asks early."
    with pytest.raises(Refusal, match="not below you"):
        f.set_personality(factory.get_agent(OTTO), "Diego", "Tone: curt.")
    message_to(scene.orch, DIEGO, "hi")
    await scene.wait_quiet()
    context = scene.specification("Diego").context_md.read_text()
    assert "## Your personality\nTone: patient." in context


async def test_learning_goes_into_the_requested_section(factory: FactoryStore, build_scene: BuildScene) -> None:
    f = build_scene(factory, default=echo).orch.tools
    diego = factory.get_agent(DIEGO)
    f.save_learning(diego, "The owner wants small commits.", section="preferences")
    assert "The owner wants small commits." in factory.read_memory(DIEGO).split("## Owner preferences")[1]
    with pytest.raises(Refusal, match="section must be"):
        f.save_learning(diego, "x", section="diary")
    with pytest.raises(Refusal, match="empty"):
        f.rewrite_memory(diego, "  ")
