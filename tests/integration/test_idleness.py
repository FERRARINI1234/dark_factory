"""An agent without a task awaits orders; past the limit, its manager is notified once and can dismiss it."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from dark_factory.domain.models import Agent
from dark_factory.mcp_server.tools import Refusal
from dark_factory.orchestrator.idle import WAITING
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, Scene, echo
from tests.support.team import DIEGO, OTTO, RAFA, SOFIA, agent

START = datetime(2026, 12, 24, 9, 0).astimezone()


@pytest.fixture
def scene(factory: FactoryStore, build_scene: BuildScene) -> Scene:
    """Default team plus Rafa, who reports to Diego (to test dismissal outside one's subtree)."""
    factory.save_agent(agent("Rafa", RAFA, DIEGO))
    factory.save_factory(replace(factory.load_factory(), idle_max_hours=4))
    factory.commit("rafa")
    return build_scene(factory, default=echo)


def _sofia(orch: Orchestrator) -> Agent:
    return orch.store.get_agent(SOFIA)


def _task_for(orch: Orchestrator, assignee: str) -> tuple[str, str]:
    orch.tools.create_spec(_sofia(orch), "Parser", "request", "goal", "done")
    spec_id = orch.store.list_specs()[-1].id
    orch.tools.create_task(_sofia(orch), spec_id, "parser", "do it", "done", assignee=assignee)
    return spec_id, orch.store.list_tasks(spec_id)[-1].id


async def test_without_a_task_the_agent_awaits_orders_and_with_one_it_is_idle(scene: Scene) -> None:
    orch = scene.orch
    assert orch.idleness.label(DIEGO) == WAITING
    _task_for(orch, "Diego")
    assert orch.idleness.label(DIEGO) == "idle"


async def test_manager_is_notified_only_once_after_the_limit(scene: Scene) -> None:
    orch = scene.orch
    assert orch.idleness.check(START) == []
    assert orch.idleness.check(START + timedelta(hours=3, minutes=59)) == []
    assert set(orch.idleness.check(START + timedelta(hours=4))) == {DIEGO, RAFA}
    assert orch.idleness.check(START + timedelta(hours=9)) == []
    notices = [m.text for m in orch.mailbox.pending_ones(SOFIA) if "awaiting orders" in m.text]
    assert len(notices) == 1 and "Diego has been awaiting orders for 4 h" in notices[0]
    assert "dismiss_agent" in notices[0]
    assert ["Rafa" in m.text for m in orch.mailbox.pending_ones(DIEGO) if "awaiting orders" in m.text] == [True]


async def test_supervisor_and_reviewer_are_not_counted(scene: Scene) -> None:
    notified = scene.orch.idleness.check(START + timedelta(days=2))
    scene.orch.idleness.check(START + timedelta(days=4))
    assert SOFIA not in notified and OTTO not in notified
    assert scene.orch.idleness.waiting_since(SOFIA) is None


async def test_assigned_task_resets_the_count(scene: Scene) -> None:
    orch = scene.orch
    orch.idleness.check(START)
    assert orch.idleness.waiting_since(DIEGO) == START
    _task_for(orch, "Diego")
    orch.idleness.check(START + timedelta(hours=5))
    assert orch.idleness.waiting_since(DIEGO) is None
    assert not [m for m in orch.mailbox.pending_ones(SOFIA) if "awaiting orders" in m.text]


async def test_null_limit_turns_the_notice_off(scene: Scene) -> None:
    orch = scene.orch
    orch.store.save_factory(replace(orch.store.load_factory(), idle_max_hours=None))
    orch.idleness.check(START)
    assert orch.idleness.check(START + timedelta(days=30)) == []


async def test_manager_dismisses_an_agent_without_a_task_and_the_memory_stays(scene: Scene) -> None:
    orch = scene.orch
    orch.store.append_memory(DIEGO, "remember this")
    text = await orch.tools.dismiss_agent(_sofia(orch), "Diego", "no data work")
    assert "dismissed" in text
    diego = orch.store.get_agent(DIEGO)
    assert not diego.active and "remember this" in orch.store.read_memory(DIEGO)
    last_one = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=orch.store.root, capture_output=True, text=True)
    assert last_one.stdout.strip() == "Sofia: dismiss Diego (no data work)"


async def test_dismissal_is_refused_in_protected_cases(scene: Scene) -> None:
    orch = scene.orch
    rafa = orch.store.get_agent(RAFA)
    with pytest.raises(Refusal, match="not below you"):
        await orch.tools.dismiss_agent(rafa, "Diego", "x")
    with pytest.raises(Refusal, match="reviewer or QA"):
        await orch.tools.dismiss_agent(_sofia(orch), "Otto", "x")
    with pytest.raises(Refusal, match="reason for the dismissal"):
        await orch.tools.dismiss_agent(_sofia(orch), "Rafa", "  ")
    _task_for(orch, "Diego")
    with pytest.raises(Refusal, match="open task"):
        await orch.tools.dismiss_agent(_sofia(orch), "Diego", "x")
    assert orch.store.get_agent(DIEGO).active
