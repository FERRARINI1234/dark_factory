"""Turn watchdog and automatic resume: a hung provider, a crashing provider and a stuck agent."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from dark_factory.domain.models import Agent
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.orchestrator.supervisor import CRASH_NOTICE, UNSTUCK_NOTICE
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import crash, get_stuck
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, answers_ok, message_to
from tests.support.team import DIEGO


@pytest.fixture
def store(factory: FactoryStore) -> FactoryStore:
    """Factory with a 5 s turn limit and three 10 ms resumes (tests hand the clock to the watchdog)."""
    s = factory
    s.save_factory(replace(s.load_factory(), turn_timeout_s=5, provider_retries=(0.01, 0.01, 0.01)))
    s.commit("config")
    return s


def _to_owner(orch: Orchestrator, text: str) -> None:
    message_to(orch, DIEGO, text)


async def test_hung_turn_gets_a_status_request_and_then_the_agent_gets_stuck(
    store: FactoryStore, build_scene: BuildScene
) -> None:
    """Past the deadline, the watchdog asks for a status; after another deadline without an answer, it closes the
    session and marks the agent stuck, notifies the manager, and new messages stay in the inbox until the owner
    resumes the agent."""

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        return [get_stuck()] if "work" in msg else []

    scene = build_scene(store, {"Diego": diego, "Sofia": answers_ok})
    orch, created_items = scene.orch, scene.sessions
    sup = orch.supervisor
    _to_owner(orch, "work")
    await scene.until(lambda: sup.busy(DIEGO))
    session = sup.sessions[DIEGO]

    start = session.turn_since
    assert start is not None
    await sup.check_turns(start + timedelta(seconds=4))
    assert session.alerted_at is None
    await sup.check_turns(start + timedelta(seconds=6))
    assert session.alerted_at is not None
    # The hung turn never ends (get_stuck()), so the status request stays in the adapter queue.
    assert created_items["Diego"][0]._turns.qsize() == 1

    await sup.check_turns(start + timedelta(seconds=12))
    assert DIEGO not in sup.sessions and sup.stuck(DIEGO)
    assert orch.telemetry.agents[DIEGO].status == "stuck"
    await scene.wait_quiet()
    notice = [m for m in created_items["Sofia"][0].received if "is stuck" in m]
    assert notice and "Diego is stuck" in notice[0]

    _to_owner(orch, "more work")
    await scene.wait_idle()
    assert DIEGO not in sup.sessions and orch.mailbox.pending_ones(DIEGO)


async def test_crashing_provider_is_resumed_by_session_id_until_attempts_run_out(
    store: FactoryStore, build_scene: BuildScene
) -> None:
    """Two crashes in a row and the session comes back, with the notice and the last input. Then endless
    crashes: 3 resumes and, on the 4th crash, the agent gets stuck."""
    crashes = {"n": 0}

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if crashes["n"] < 2:
            crashes["n"] += 1
            return [crash(137)]
        return [AdapterEvent("text", {"text": "back"})]

    scene = build_scene(store, {"Diego": diego, "Sofia": answers_ok})
    orch, created_items = scene.orch, scene.sessions
    _to_owner(orch, "work on T-01")
    await scene.wait_quiet()

    adapters = created_items["Diego"]
    assert len(adapters) == 3
    first_one = adapters[0].session_id
    assert all(a.resumed_from == first_one for a in adapters[1:])
    assert adapters[2].received[0].startswith(CRASH_NOTICE) and "work on T-01" in adapters[2].received[0]
    assert orch.supervisor.states.read(DIEGO).attempts == 0
    assert not orch.supervisor.stuck(DIEGO)

    crashes["n"] = -10
    _to_owner(orch, "again")
    await scene.wait_quiet()
    assert (
        len(created_items["Diego"]) == 3 + 3
    )  # the live session crashes and is resumed 3 times; the 4th crash makes it stuck
    assert orch.supervisor.stuck(DIEGO)
    assert "crashed 3 times" in (orch.supervisor.states.read(DIEGO).reason or "")


async def test_owner_resumes_a_stuck_agent_and_it_continues_the_same_session(
    store: FactoryStore, build_scene: BuildScene
) -> None:
    stuck_one = {"yes": True}

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if stuck_one["yes"]:
            return [get_stuck()]
        return [AdapterEvent("text", {"text": "continued"})]

    scene = build_scene(store, {"Diego": diego, "Sofia": answers_ok})
    orch, created_items = scene.orch, scene.sessions
    _to_owner(orch, "work")
    await scene.until(lambda: orch.supervisor.busy(DIEGO))
    await orch.supervisor.get_stuck(DIEGO, "test_case")
    assert orch.supervisor.stuck(DIEGO)

    stuck_one["yes"] = False
    await orch.supervisor.resume_agent(DIEGO)
    await scene.wait_quiet()
    assert not orch.supervisor.stuck(DIEGO)
    last_one = created_items["Diego"][-1]
    assert last_one.resumed_from == created_items["Diego"][0].session_id
    assert last_one.received[0].startswith(UNSTUCK_NOTICE)
    assert orch.telemetry.agents[DIEGO].status == "awaiting_orders"  # resumed, without a task: awaiting orders


async def test_stuck_agent_stays_stuck_after_a_restart(store: FactoryStore, build_scene: BuildScene) -> None:
    scene = build_scene(store, {"Diego": answers_ok, "Sofia": answers_ok})
    scene.orch.supervisor._mark_stuck(DIEGO, "test_case")
    await scene.wait_quiet()
    await scene.orch.stop()
    other_one = build_scene(store, {"Diego": answers_ok, "Sofia": answers_ok}).orch
    assert other_one.supervisor.stuck(DIEGO) and other_one.telemetry.agents[DIEGO].status == "stuck"


async def test_paused_factory_does_not_reopen_a_crashed_session_and_resumes_it_later(
    store: FactoryStore, build_scene: BuildScene
) -> None:
    """Reopening a session costs money: while the factory is paused, the resume waits. When the factory resumes,
    the agent comes back in the same session, with the crash notice and the last input."""
    crashed = {"yes": False}

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if not crashed["yes"]:
            crashed["yes"] = True
            orch.pause()  # the owner pauses while the turn runs; then the provider crashes
            return [crash(137)]
        return [AdapterEvent("text", {"text": "back"})]

    scene = build_scene(store, {"Diego": diego, "Sofia": answers_ok})
    orch, created_items = scene.orch, scene.sessions
    _to_owner(orch, "work on T-01")
    await scene.wait_idle()
    assert len(created_items["Diego"]) == 1, "while paused, the factory must not reopen the session"
    assert not orch.supervisor.stuck(DIEGO)

    orch.resume()
    await scene.wait_quiet()
    assert len(created_items["Diego"]) == 2
    second = created_items["Diego"][1]
    assert second.resumed_from == created_items["Diego"][0].session_id
    assert any(CRASH_NOTICE in m and "work on T-01" in m for m in second.received)


async def test_scheduled_resume_counts_as_work_in_progress(factory: FactoryStore, build_scene: BuildScene) -> None:
    """Between the crash and the resume there is no turn or delivery, but the factory is not quiet: it will resume."""
    factory.save_factory(replace(factory.load_factory(), provider_retries=(0.3,)))
    factory.commit("config")

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        return [crash(137)] if "work" in msg else []

    scene = build_scene(factory, {"Diego": diego, "Sofia": answers_ok})
    _to_owner(scene.orch, "work")
    await scene.until(lambda: DIEGO in scene.orch.supervisor.pending_resumes)
    assert scene.orch.scheduler.in_progress
    await scene.wait_quiet()
    assert not scene.orch.supervisor.pending_resumes and len(scene.sessions["Diego"]) == 2
