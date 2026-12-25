"""Continuous use end to end with the Fake adapter and the real flow (git, checks, local host).

Two specs in a row, external commits on the base, two tasks in parallel, checks that fail once, a hung turn
caught by the watchdog, an orchestrator restart in the middle of a task and a stuck agent resumed by the owner."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dark_factory.domain.models import Agent, Checks, SpecStatus, TaskStatus
from dark_factory.mcp_server.tools import _worktree_name
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import get_stuck
from dark_factory.store.factory_store import FactoryStore
from tests.support.git import IDENTITY, commit_all, external_commit, git, work_folder
from tests.support.orchestration import USAGE, BuildScene, Scene, real_flow, request
from tests.support.team import DIEGO, RAFA, SOFIA, agent

CHECKS = 'if [ -f broken.txt ]; then echo "FAILED: broken.txt"; exit 1; fi'


class Team:
    """Scripts for Sofia, Diego, Rafa and Otto; the flags say who gets stuck in each phase of the scenario."""

    def __init__(self) -> None:
        self.rafa_stuck = True
        self.owner_stuck = True
        self.owner_in_between = False
        self.checks_failed = 0

    async def sofia(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        if "Request A" in msg:
            f.create_spec(me, "Parser", msg, "read and validate", "tests pass")
            f.create_task(me, "SPEC-001", "Read", "d", "ok", assignee="Diego")
            f.create_task(me, "SPEC-001", "Validate", "d", "ok", assignee="Rafa")
            f.assign_task(me, "Diego", "Do T-01", "SPEC-001", "T-01")
            f.assign_task(me, "Rafa", "Do T-02", "SPEC-001", "T-02")
        elif "Request B" in msg:
            f.create_spec(me, "Export", msg, "export", "tests pass")
            f.create_task(me, "SPEC-002", "CSV", "d", "ok", assignee="Diego")
            f.create_task(me, "SPEC-002", "JSON", "d", "ok", assignee="Rafa")
            f.assign_task(me, "Rafa", "Do SPEC-002/T-02", "SPEC-002", "T-02")
        elif "Rafa is stuck" in msg:
            f.assign_task(me, "Diego", "Do SPEC-002/T-01", "SPEC-002", "T-01")
        for spec, tid in (("SPEC-001", "T-01"), ("SPEC-001", "T-02"), ("SPEC-002", "T-01"), ("SPEC-002", "T-02")):
            if "[completion from" in msg and f"{spec} · {tid}]" in msg:
                await f.integrate_task(me, spec, tid)
                self.checks_failed += orch.store.get_task(spec, tid).status is not TaskStatus.DONE
        return USAGE

    async def diego(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        if "Do T-01" in msg:
            folder = work_folder(await f.start_task(me, "SPEC-001", "T-01"))
            commit_all(folder, "broken.txt", "forgot it\n")
            commit_all(folder, "read.py", "read = 1\n")
            await f.report_done(me, "SPEC-001", "T-01", "read.py ready")
        elif "FAILED: broken.txt" in msg:  # the integration checks returned T-01 with their output
            folder = orch.worktrees.folder("SPEC-001", _worktree_name(me))
            git(folder, "rm", "-q", "broken.txt")
            git(folder, *IDENTITY, "commit", "-qm", "remove broken")
            await f.report_done(me, "SPEC-001", "T-01", "fixed")
        elif "Do SPEC-002/T-01" in msg and self.owner_stuck:
            folder = work_folder(await f.start_task(me, "SPEC-002", "T-01"))
            commit_all(folder, "csv.py", "csv = 1\n")
            self.owner_in_between = True
            return [get_stuck()]  # the process dies here, before reporting
        elif "The factory restarted" in msg and "SPEC-002/T-01" in msg:
            await f.start_task(me, "SPEC-002", "T-01")
            await f.report_done(me, "SPEC-002", "T-01", "csv.py ready")
        return USAGE

    async def rafa(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        if "Do T-02" in msg:
            folder = work_folder(await f.start_task(me, "SPEC-001", "T-02"))
            commit_all(folder, "validate.py", "validate = 1\n")
            await f.report_done(me, "SPEC-001", "T-02", "validate.py ready")
        elif "Do SPEC-002/T-02" in msg:
            if self.rafa_stuck:
                return [get_stuck()]
            folder = work_folder(await f.start_task(me, "SPEC-002", "T-02"))
            commit_all(folder, "json_.py", "json_ = 1\n")
            await f.report_done(me, "SPEC-002", "T-02", "json_.py ready")
        return USAGE

    async def otto(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        for spec in ("SPEC-001", "SPEC-002"):
            if "Review PR" in msg and spec in msg:
                await orch.tools.review_pr(me, spec, "approve", "ok")
        return USAGE

    def build(self, build_scene: BuildScene, store: FactoryStore) -> Scene:
        scripts = {"Sofia": self.sofia, "Diego": self.diego, "Rafa": self.rafa, "Otto": self.otto}
        return build_scene(store, scripts, flow=real_flow)


@pytest.fixture
def store(cloned_factory: FactoryStore) -> FactoryStore:
    s = cloned_factory
    s.save_agent(agent("Rafa", RAFA, SOFIA))
    s.save_factory(replace(s.load_factory(), checks=Checks(CHECKS)))
    s.commit("Rafa and checks")
    return s


async def test_two_specs_in_a_row_survive_checks_watchdog_and_restart(
    store: FactoryStore, remote_repo: Path, tmp_path: Path, build_scene: BuildScene
) -> None:
    start = time.monotonic()
    team = Team()

    # --- SPEC-001: two tasks in parallel, checks fail once, merge
    scene1 = team.build(build_scene, store)
    orch1 = scene1.orch
    request(orch1, "Request A: parser")
    await scene1.until(lambda: store.get_spec("SPEC-001").status is SpecStatus.ARCHIVED)
    assert team.checks_failed == 1

    # --- the base moves between the specs; SPEC-002 starts from it
    external_commit(remote_repo, tmp_path / "outside-1", "external1.py")
    request(orch1, "Request B: export")
    await scene1.until(lambda: orch1.supervisor.busy(RAFA))  # Rafa hung in the turn

    # --- watchdog: status request, no answer, Rafa stuck and Sofia notified
    now = datetime.now().astimezone()
    limit = store.load_factory().turn_timeout_s
    await orch1.supervisor.check_turns(now + timedelta(seconds=limit + 1))
    await orch1.supervisor.check_turns(now + timedelta(seconds=2 * limit + 3))
    assert orch1.supervisor.stuck(RAFA)

    # --- Sofia hands SPEC-002/T-01 to Diego, who hangs mid-turn; the factory stops with the turn open
    await scene1.until(lambda: team.owner_in_between and orch1.supervisor.busy(DIEGO))
    assert store.get_task("SPEC-002", "T-01").status is TaskStatus.DOING
    await orch1.stop()
    external_commit(remote_repo, tmp_path / "outside-2", "external2.py")

    # --- restart: Diego resumes SPEC-002/T-01; Rafa stays stuck until the owner resumes her
    team.owner_stuck = False
    team.rafa_stuck = False
    scene2 = team.build(build_scene, store)
    orch2 = scene2.orch
    orch2.scheduler.resume_after_restart()
    await scene2.until(lambda: store.get_task("SPEC-002", "T-01").status is TaskStatus.DONE)
    assert orch2.supervisor.stuck(RAFA)
    await orch2.supervisor.resume_agent(RAFA)
    await scene2.until(lambda: store.get_spec("SPEC-002").status is SpecStatus.ARCHIVED)
    await orch2.stop()

    log = git(remote_repo, "log", "--format=%s", "main").splitlines()
    assert log[:2] == ["T-02: JSON", "T-01: CSV"] and {"T-01: Read", "T-02: Validate"} <= set(log)
    files = set(git(remote_repo, "ls-tree", "--name-only", "main").split())
    assert {"read.py", "validate.py", "csv.py", "json_.py", "external1.py", "external2.py"} <= files
    assert "broken.txt" not in files
    assert len(list((store.runtime / "checks").rglob("*.log"))) >= 7
    assert time.monotonic() - start < 60
