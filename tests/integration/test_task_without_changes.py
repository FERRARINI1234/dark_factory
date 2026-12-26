"""A task whose work is not in the repository (a knowledge map, an analysis) can end without a commit, but only by
the reviewer's explicit choice and never discarding work left in the assignee's worktree."""

from __future__ import annotations

import pytest

from dark_factory.domain.models import SpecStatus, TaskStatus
from dark_factory.mcp_server.tools import Refusal
from tests.support.bench import Bench
from tests.support.git import commit_all


async def _reported_without_commit(b: Bench) -> tuple[str, str]:
    s = b.spec("Knowledge first")
    t = b.task(s, "Map the code")
    await b.start(s, t)
    await b.f.report_done(b.diego, s, t, "map saved with knowledge_save")
    return s, t


async def test_integrating_a_task_without_changes_explains_the_flag(bench: Bench) -> None:
    s, t = await _reported_without_commit(bench)
    with pytest.raises(Refusal, match="without_changes=true"):
        await bench.f.integrate_task(bench.sofia, s, t)
    assert bench.store.get_task(s, t).awaiting_review is True


async def test_the_reviewer_finishes_it_without_a_commit_and_the_spec_goes_on(bench: Bench) -> None:
    b = bench
    s, t1 = await _reported_without_commit(b)
    assert "without repository changes" in await b.f.integrate_task(b.sofia, s, t1, without_changes=True)
    done = b.store.get_task(s, t1)
    assert (done.status, done.commit, done.awaiting_review) == (TaskStatus.DONE, None, False)

    await b.run(s, b.task(s, "Add the line"), "readme.md", "Run: python -m demo\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert "Run: python -m demo" in b.remote_file("readme.md")


async def test_the_flag_is_refused_when_the_worktree_has_work(bench: Bench) -> None:
    b = bench
    s = b.spec("Forgot")
    t = b.task(s, "Code")
    commit_all(await b.start(s, t), "code.py", "x = 1\n")
    await b.f.report_done(b.diego, s, t, "done")
    with pytest.raises(Refusal, match=r"code\.py"):
        await b.f.integrate_task(b.sofia, s, t, without_changes=True)
    assert b.store.get_task(s, t).status is TaskStatus.DOING
