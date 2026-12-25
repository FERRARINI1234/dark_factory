"""Specs always start from the current base: rebase when main moves, and a sync task when there is a conflict."""

from __future__ import annotations

import pytest

from dark_factory.domain.models import SpecStatus, TaskStatus
from dark_factory.mcp_server.tools import SYNC, Refusal
from tests.support.bench import Bench
from tests.support.git import git


async def _approve(b: Bench, spec_id: str) -> None:
    assert b.store.get_spec(spec_id).status is SpecStatus.IN_REVIEW
    await b.f.review_pr(b.otto, spec_id, "approve", "ok")


async def test_new_spec_starts_from_current_main_with_merges_and_external_commits(bench: Bench) -> None:
    b = bench
    s1 = b.spec("First")
    await b.run(s1, b.task(s1, "A"), "a.py", "a = 1\n")
    await _approve(b, s1)
    assert b.store.get_spec(s1).status is SpecStatus.ARCHIVED

    b.external_commit("external.py", "x = 1\n")
    s2 = b.spec("Second")
    t = b.task(s2, "B")
    folder = await b.start(s2, t)
    assert (folder / "a.py").exists() and (folder / "external.py").exists()


async def test_main_moved_without_conflict_rebase_keeps_one_commit_per_task(bench: Bench) -> None:
    b = bench
    s = b.spec("Two tasks")
    t1, t2 = b.task(s, "One"), b.task(s, "Two")
    await b.run(s, t1, "one.py", "one = 1\n")
    b.external_commit("external.py", "x = 1\n")
    await b.run(s, t2, "two.py", "two = 2\n")
    assert b.store.get_spec(s).status is SpecStatus.IN_REVIEW
    await _approve(b, s)
    assert b.remote_log()[:3] == ["T-02: Two", "T-01: One", "external: external.py"]
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED


async def test_conflict_with_main_becomes_a_sync_task_for_the_supervisor(bench: Bench) -> None:
    """The rebase stops on the conflict; Sofia resolves it in the integration worktree and calls finish_sync."""
    b = bench
    s = b.spec("Conflict")
    t1 = b.task(s, "Change app")
    other = b.task(s, "Other")
    await b.run(s, t1, "app.py", "print('from the spec')\n")
    b.external_commit("app.py", "print('from outside')\n")
    await b.run(s, other, "other.py", "o = 1\n")

    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.IN_PROGRESS and spec.pr.url is None
    sync = [t for t in b.store.list_tasks(s) if t.system == SYNC]
    assert len(sync) == 1 and sync[0].status is TaskStatus.DOING and sync[0].assignee == b.sofia.uuid
    assert "app.py" in b.mail.messages[-1].text
    assert await b.worktrees.rebase_in_progress(s)

    with pytest.raises(Refusal, match="finish_sync"):
        await b.f.integrate_task(b.sofia, s, sync[0].id)
    assert "still conflicts" in await b.f.finish_sync(b.sofia, s)

    integration = b.worktrees.folder(s, "integration")
    (integration / "app.py").write_text("print('from the spec and from outside')\n")
    git(integration, "add", "app.py")
    assert "synced" in await b.f.finish_sync(b.sofia, s)

    assert b.store.get_task(s, sync[0].id).status is TaskStatus.DONE
    await _approve(b, s)
    assert b.remote_file("app.py") == "print('from the spec and from outside')\n"
    assert b.remote_log()[:3] == ["T-02: Other", "T-01: Change app", "external: app.py"]


async def test_main_moved_after_the_pr_and_the_spec_syncs_before_the_merge(bench: Bench) -> None:
    b = bench
    s = b.spec("Late merge")
    await b.run(s, b.task(s, "A"), "a.py", "a = 1\n")
    b.external_commit("late.py", "t = 1\n")
    await _approve(b, s)
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert b.remote_log()[:2] == ["T-01: A", "external: late.py"]
    assert b.remote_file("late.py") == "t = 1\n"
