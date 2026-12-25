"""A spec's cycle end to end: request, tasks, integration, PR, change request and merge.

The orchestrator, git, local host and spec flow are the production ones; only the LLMs are FakeAdapter scripts.
"""

from __future__ import annotations

from pathlib import Path

from dark_factory.domain.models import Agent, SpecStatus
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.timeline import line_with_cost
from tests.support.git import commit_all, git, log_main, work_folder
from tests.support.orchestration import USAGE, BuildScene, real_flow, request


def _completion(msg: str, task: str) -> bool:
    """Diego reported `task` done: the turn carries his completion message for that task."""
    return "[completion from Diego" in msg and f"SPEC-001 · {task}]" in msg


class Team:
    """Deterministic scripts: Sofia plans and integrates, Diego executes, Otto reviews (requests changes once)."""

    def __init__(self) -> None:
        self.reviews = 0

    async def sofia(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        if "Request" in msg:
            f.create_spec(me, "YAML parser", msg, "read YAML", "tests pass")
            f.create_task(me, "SPEC-001", "Read YAML", "d", "ok", assignee="Diego")
            f.create_task(me, "SPEC-001", "Validate YAML", "d", "ok", assignee="Diego")
            f.assign_task(me, "Diego", "Do T-01", "SPEC-001", "T-01")
        elif _completion(msg, "T-01"):
            await f.integrate_task(me, "SPEC-001", "T-01")
            f.assign_task(me, "Diego", "Do T-02", "SPEC-001", "T-02")
        elif _completion(msg, "T-02"):
            await f.integrate_task(me, "SPEC-001", "T-02")
        elif "requested changes" in msg:
            f.create_task(me, "SPEC-001", "Handle empty file", "d", "ok", assignee="Diego")
            f.assign_task(me, "Diego", "Do T-03", "SPEC-001", "T-03")
        elif _completion(msg, "T-03"):
            await f.integrate_task(me, "SPEC-001", "T-03")
        return USAGE

    async def diego(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        for tid, file in (("T-01", "read.py"), ("T-02", "validate.py"), ("T-03", "empty.py")):
            if f"Do {tid}" in msg:
                folder = work_folder(await f.start_task(me, "SPEC-001", tid))
                commit_all(folder, file, f"# {tid}\n")
                await f.report_done(me, "SPEC-001", tid, f"{file} ready")
        return USAGE

    async def otto(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if "Review PR" in msg:
            self.reviews += 1
            if self.reviews == 1:
                await orch.tools.review_pr(me, "SPEC-001", "request_changes", "Empty files are not handled.")
            else:
                await orch.tools.review_pr(me, "SPEC-001", "approve", "All good.")
        return USAGE


async def test_request_to_merged_pr_with_one_round_of_changes(
    cloned_factory: FactoryStore, remote_repo: Path, build_scene: BuildScene
) -> None:
    store = cloned_factory
    team = Team()
    scene = build_scene(store, {"Sofia": team.sofia, "Diego": team.diego, "Otto": team.otto}, flow=real_flow)
    request(scene.orch, "Request: YAML parser")
    await scene.wait_quiet(deadline=20)

    spec = store.get_spec("SPEC-001")
    assert spec.status is SpecStatus.ARCHIVED
    assert spec.pr.url == "local://pr/1" and spec.pr.status == "merged"
    assert team.reviews == 2

    assert log_main(remote_repo)[:3] == ["T-03: Handle empty file", "T-02: Validate YAML", "T-01: Read YAML"]
    assert not (store.root / "worktrees" / "spec-001").exists()

    line = [
        (ev["kind"], ev.get("action") or ev.get("status") or ev.get("decision") or ev.get("label"))
        for ev in line_with_cost(store.runtime, "SPEC-001")
    ]
    milestones = [m for m in line if m[0] != "commit" and (m[0] != "task" or m[1] in ("created", "integrated"))]
    commits = [ev for ev in line_with_cost(store.runtime, "SPEC-001") if ev["kind"] == "commit"]
    assert [ev["action"] for ev in commits].count("integrated") == 3 and commits[-1]["action"] == "merged"
    snapshot = commits[-1]["commits"]
    assert [c["task"] for c in snapshot] == ["T-01", "T-02", "T-03"]
    assert [c["sha"] for c in snapshot] == git(remote_repo, "log", "--reverse", "--format=%H", "-3", "main").split()
    assert all(c["added"] > 0 and c["files"] for c in snapshot)
    assert milestones == [
        ("spec", "in_progress"),
        ("task", "created"),
        ("task", "created"),
        ("task", "integrated"),
        ("task", "integrated"),
        ("spec", "tasks_done"),
        ("spec", "pr_open"),
        ("spec", "in_review"),
        ("review", "request_changes"),
        ("spec", "changes_requested"),
        ("spec", "in_progress"),
        ("task", "created"),
        ("task", "integrated"),
        ("spec", "tasks_done"),
        ("spec", "pr_open"),
        ("spec", "in_review"),
        ("review", "approve"),
        ("spec", "approved"),
        ("spec", "merged"),
        ("spec", "archived"),
    ]
    history = (store.root / "knowledge" / "history" / "spec-001.md").read_text()
    assert "## How it went" in history and "PR review: request_changes" in history
