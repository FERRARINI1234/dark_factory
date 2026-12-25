"""A restarted factory (kill -9 in the middle of work) resumes only those with pending work, by session_id."""

from __future__ import annotations

from dataclasses import replace

from dark_factory.domain.models import Agent, MessageKind, TaskStatus
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import get_stuck
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, answers_ok, message_to
from tests.support.team import DIEGO, SOFIA


async def test_restart_mid_task_resumes_the_session_with_the_pending_list(
    factory: FactoryStore, build_scene: BuildScene
) -> None:
    store = factory

    async def owner_working(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        return [get_stuck()]  # the process will "die" in the middle of this turn

    scene1 = build_scene(store, {"Diego": owner_working, "Sofia": answers_ok, "Otto": answers_ok})
    orch1, created1 = scene1.orch, scene1.sessions
    f = orch1.tools
    sofia = store.get_agent(SOFIA)
    f.create_spec(sofia, "Parser", "d", "o", "p")
    f.create_task(sofia, "SPEC-001", "Read YAML", "d", "p", assignee="Diego")
    t = store.list_tasks("SPEC-001")[0]
    store.save_task(replace(t, status=TaskStatus.DOING))
    message_to(orch1, DIEGO, "do T-01", sender=SOFIA, kind=MessageKind.ASSIGNMENT, spec="SPEC-001")
    await scene1.until(lambda: orch1.supervisor.busy(DIEGO))
    old_session = created1["Diego"][0].session_id
    # kill -9: no stop() and no turn end; the next orchestrator only reads the files.

    scene2 = build_scene(store, {"Diego": answers_ok, "Sofia": answers_ok, "Otto": answers_ok})
    orch2, created2 = scene2.orch, scene2.sessions
    orch2.scheduler.resume_after_restart()
    await scene2.wait_quiet()

    diego = created2["Diego"][0]
    assert diego.resumed_from == old_session
    notice = diego.received[0]
    assert "The factory restarted" in notice and 'SPEC-001/T-01 "Read YAML"' in notice and "do T-01" in notice
    assert "Sofia" not in created2 and "Otto" not in created2  # without pending work, nobody else wakes up
    assert not orch2.supervisor.states.read(DIEGO).in_turn


async def test_restart_without_pending_work_resumes_nobody(factory: FactoryStore, build_scene: BuildScene) -> None:
    store = factory
    scene = build_scene(store, {"Diego": answers_ok, "Sofia": answers_ok, "Otto": answers_ok})
    scene.orch.scheduler.resume_after_restart()
    await scene.wait_quiet()
    assert scene.sessions == {}
