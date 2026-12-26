"""Orchestrator with scripted agents: who wakes up, when, with what context and at what cost."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.domain.models import DEFAULT_DENY, Agent, Sandbox, TaskStatus
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.orchestrator.supervisor import _works_in_integration
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.git import commit_all, work_folder
from tests.support.orchestration import BuildScene, request, silent
from tests.support.team import DIEGO, SOFIA


async def sofia(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
    f = orch.tools
    if "Request" in msg:
        f.create_spec(me, "Parser", msg, "read YAML", "tests pass")
        f.create_task(me, "SPEC-001", "Read YAML", "d", "tests", assignee="Diego")
        f.assign_task(me, "Diego", "Do T-01", "SPEC-001", "T-01")
    elif "[completion from Diego" in msg and "T-01" in msg:
        await f.integrate_task(me, "SPEC-001", "T-01")
    return [AdapterEvent("usage", tokens_in=10, tokens_out=5, context=1000)]


async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
    f = orch.tools
    if "Do T-01" in msg:
        folder = work_folder(await f.start_task(me, "SPEC-001", "T-01"))
        commit_all(folder, "parser.py", "def read():\n    return {}\n")
        await f.report_done(me, "SPEC-001", "T-01", "parser ready")
    return [AdapterEvent("usage", tokens_in=10, tokens_out=5, context=1000)]


async def test_request_becomes_spec_and_task_integrated_by_the_agents(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    """Sofia creates and assigns; Diego commits and reports; Sofia integrates. 4 turns of US$ 0.001 each."""
    store = cloned_factory
    scene = build_scene(store, {"Sofia": sofia, "Diego": diego, "Otto": silent})
    request(scene.orch, "Request: create a YAML parser")
    await scene.wait_quiet()
    t = store.get_task("SPEC-001", "T-01")
    assert t.status is TaskStatus.DONE and t.commit
    assert len(scene.sessions["Sofia"]) == 1 and len(scene.sessions["Diego"]) == 1
    assert scene.orch.telemetry.total_cost == pytest.approx(0.001 * 4)
    assert list((store.runtime / "traces").glob("*.jsonl"))
    context = (store.runtime / "sessions" / DIEGO / "context.md").read_text()
    assert "You are **Diego**" in context and "Manager: Sofia" in context


async def test_full_context_renews_the_session_carrying_the_handoff(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    """Above the context limit the factory asks for `save_handoff`, closes the session and opens another with it."""

    async def greedy(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if "save_handoff" in msg:
            orch.tools.save_handoff(me, "Was on the parser; tests are missing.")
            return []
        context = 110_000 if "Request" in msg else 2_000
        return [AdapterEvent("usage", tokens_in=1, tokens_out=1, context=context)]

    scene = build_scene(cloned_factory, {"Sofia": greedy, "Diego": silent, "Otto": silent})
    request(scene.orch, "Request: something big")
    await scene.wait_quiet()
    assert len(scene.sessions["Sofia"]) == 2
    new = scene.sessions["Sofia"][1]
    assert "Session renewed" in new.received[0]
    assert "tests are missing" in (cloned_factory.runtime / "sessions" / SOFIA / "context.md").read_text()


async def test_paused_factory_wakes_nobody(cloned_factory: FactoryStore, build_scene: BuildScene) -> None:
    scene = build_scene(cloned_factory, default=silent)
    scene.orch.pause()
    request(scene.orch, "Request: x")
    await scene.wait_idle()
    assert "Sofia" not in scene.sessions


async def test_resuming_the_factory_delivers_what_arrived_during_the_pause(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    scene = build_scene(cloned_factory, default=silent)
    scene.orch.pause()
    request(scene.orch, "Request: x")
    await scene.wait_idle()
    scene.orch.resume()
    await scene.wait_quiet()
    assert len(scene.sessions["Sofia"]) == 1


async def test_spending_over_the_budget_pauses_the_factory(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    """Each FakeAdapter turn costs US$ 0.001: the 2nd turn goes over the 0.0015 budget and the factory pauses."""
    scene = build_scene(cloned_factory, default=silent)
    scene.orch.brakes.budget_usd = 0.0015
    request(scene.orch, "Request: x")
    await scene.wait_quiet()
    request(scene.orch, "Request: y")
    request(scene.orch, "Request: z")
    await scene.wait_quiet()
    assert scene.orch.brakes.paused and "budget" in (scene.orch.brakes.reason or "")


async def test_session_opens_with_the_denied_commands_of_the_committed_factory_md(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    assert factory.load_factory().sandbox.deny == DEFAULT_DENY
    factory.save_factory(replace(factory.load_factory(), sandbox=Sandbox(("rm",))))
    factory.commit("sandbox")
    scene = build_scene(factory, {"Diego": silent})
    await scene.orch.supervisor.send(DIEGO, "hi")
    await scene.wait_quiet()
    assert scene.specification("Diego").deny_commands == ("rm",)


async def test_memory_over_the_limit_comes_with_a_consolidation_request_in_the_handoff(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    store = cloned_factory
    store.save_factory(replace(store.load_factory(), memory_max_lines=5))
    for i in range(6):
        store.append_memory(SOFIA, f"learning {i}")
    store.commit("big memory")
    asks: list[str] = []

    async def greedy(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if "save_handoff" in msg:
            asks.append(msg)
            orch.tools.rewrite_memory(me, "## Learnings\n- everything summed up in one line\n")
            orch.tools.save_handoff(me, "ok")
            return []
        return [AdapterEvent("usage", tokens_in=1, tokens_out=1, context=110_000 if "Request" in msg else 2_000)]

    scene = build_scene(store, {"Sofia": greedy, "Diego": silent, "Otto": silent})
    request(scene.orch, "Request: something big")
    await scene.wait_quiet()
    assert "consolidate it" in asks[0] and "rewrite_memory" in asks[0]
    assert "everything summed up in one line" in store.read_memory(SOFIA)
    assert "learning 3" not in store.read_memory(SOFIA)


async def test_session_runs_in_the_agent_folder_within_the_factory_boundary(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    scene = build_scene(factory, default=silent)
    request(scene.orch, "Request: x")
    await scene.wait_quiet()
    spec = scene.specification("Sofia")
    assert spec.cwd == factory.root / "worktrees" / "sofia-aaaaaaaa"
    assert spec.boundary is not None and spec.boundary.level.value == "rules"
    assert factory.root / ".runtime" in spec.boundary.denied
    assert spec.boundary.integration_writable  # the Supervisor integrates and resolves conflicts
    diego = factory.get_agent(DIEGO)
    assert not _works_in_integration(diego, factory.load_factory(), factory.list_agents())
