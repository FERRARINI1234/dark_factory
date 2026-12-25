"""Budget per spec: the spec that reaches its budget stops and the other goes on; raising it releases the messages."""

from __future__ import annotations

from dataclasses import replace

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import Agent
from dark_factory.orchestrator.budget import InvalidBudget
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import USAGE, BuildScene, message_to, silent
from tests.support.team import DIEGO, SOFIA


async def test_one_spec_blocks_and_the_other_goes_on(factory: FactoryStore, build_scene: BuildScene) -> None:
    factory.save_factory(replace(factory.load_factory(), budget_per_spec_usd=1.0))
    factory.commit("budget per spec")
    received: list[str] = []

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        received.append(msg)
        return USAGE

    scene = build_scene(factory, {"Diego": diego}, default=silent)
    sofia = factory.get_agent(SOFIA)
    for title in ("Pricey", "Cheap"):
        scene.orch.tools.create_spec(sofia, title, "d", "o", "p")
    scene.orch.telemetry.record_span({"agent": DIEGO, "spec": "SPEC-001", "cost_usd": 1.2})

    assert scene.orch.budget.check() == ["SPEC-001"]
    assert factory.get_spec("SPEC-001").budget_blocked
    assert not factory.get_spec("SPEC-002").budget_blocked

    message_to(scene.orch, DIEGO, "continue the pricey one", spec="SPEC-001")
    message_to(scene.orch, DIEGO, "continue the cheap one", spec="SPEC-002")
    await scene.wait_quiet()
    assert any("continue the cheap one" in m for m in received)
    assert not any("continue the pricey one" in m for m in received)

    with pytest.raises(InvalidBudget, match="positive"):
        scene.orch.budget.raise_budget("SPEC-001", 0)
    assert scene.orch.budget.raise_budget("SPEC-001", 5) == 6.0
    await scene.wait_quiet()
    assert not factory.get_spec("SPEC-001").budget_blocked
    assert any("continue the pricey one" in m for m in received)


async def test_raise_budget_from_the_cli_with_the_factory_offline(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    factory.save_factory(replace(factory.load_factory(), budget_per_spec_usd=1.0))
    factory.commit("budget per spec")
    orch = build_scene(factory, default=silent).orch
    orch.tools.create_spec(factory.get_agent(SOFIA), "Pricey", "d", "o", "p")
    orch.telemetry.record_span({"agent": DIEGO, "spec": "SPEC-001", "cost_usd": 3.0})
    orch.budget.check()

    r = CliRunner().invoke(app, ["spec", "raise-budget", "spec-001", "--amount", "1", "-f", str(factory.root)])
    assert r.exit_code == 0 and "still blocked" in r.output
    r = CliRunner().invoke(app, ["spec", "raise-budget", "SPEC-001", "--amount", "5", "-f", str(factory.root)])
    assert r.exit_code == 0 and "budget now US$ 7.00; released" in r.output
    assert "BLOCKED" not in CliRunner().invoke(app, ["status", "-f", str(factory.root)]).output


async def test_turn_with_cost_blocks_the_spec_without_a_manual_call(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    factory.save_factory(replace(factory.load_factory(), budget_per_spec_usd=0.0005))
    factory.commit("budget per spec")

    scene = build_scene(factory, default=silent)  # each fake turn costs US$ 0.001, over the budget
    scene.orch.tools.create_spec(factory.get_agent(SOFIA), "Pricey", "d", "o", "p")
    scene.orch.supervisor.current_task[DIEGO] = ("SPEC-001", "T-01")  # the cost goes to the task at hand
    message_to(scene.orch, DIEGO, "start", spec="SPEC-001")
    await scene.wait_quiet()

    assert factory.get_spec("SPEC-001").budget_blocked


async def test_raising_the_budget_releases_held_messages_in_arrival_order(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    factory.save_factory(replace(factory.load_factory(), budget_per_spec_usd=1.0))
    factory.commit("budget per spec")
    received: list[str] = []

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        received.append(msg)
        return USAGE

    scene = build_scene(factory, {"Diego": diego}, default=silent)
    scene.orch.tools.create_spec(factory.get_agent(SOFIA), "Pricey", "d", "o", "p")
    scene.orch.telemetry.record_span({"agent": DIEGO, "spec": "SPEC-001", "cost_usd": 1.2})
    scene.orch.budget.check()
    for text in ("a1", "a2", "a3"):
        message_to(scene.orch, DIEGO, text, spec="SPEC-001")
        await scene.wait_quiet()
    assert received == []

    scene.orch.budget.raise_budget("SPEC-001", 5)
    await scene.wait_quiet()

    joined = "\n".join(received)
    positions = [joined.find(t) for t in ("a1", "a2", "a3")]
    assert -1 not in positions and positions == sorted(positions)
