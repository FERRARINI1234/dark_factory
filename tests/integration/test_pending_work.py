"""start_task does not discard work the executor left in the worktree that was not integrated yet."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.mcp_server.tools import Refusal
from tests.support.bench import Bench
from tests.support.git import commit_all


async def _second_task_with_leftover(b: Bench) -> tuple[str, str, Path]:
    """Diego delivers T-01, then commits in the worktree before starting T-02 (the mistake seen with Cursor)."""
    s = b.spec("Pending")
    await b.run(s, b.task(s, "One"), "one.py", "one = 1\n")
    t2 = b.task(s, "Two")
    folder = b.owner_worktree(s)
    commit_all(folder, "two.py", "two = 2\n")
    return s, t2, folder


async def test_already_integrated_work_does_not_count_as_pending(bench: Bench) -> None:
    b = bench
    s = b.spec("Clean")
    await b.run(s, b.task(s, "One"), "one.py", "one = 1\n")
    t2 = b.task(s, "Two")
    assert await b.integration.pending_work(s, b.owner_worktree(s).name) == []
    assert "in progress" in await b.f.start_task(b.diego, s, t2)


async def test_start_refuses_and_keeps_unintegrated_commits_and_files(bench: Bench) -> None:
    b = bench
    s, t2, folder = await _second_task_with_leftover(b)
    with pytest.raises(Refusal, match=r"two\.py") as exc:
        await b.f.start_task(b.diego, s, t2)
    assert "existing_work='keep'" in str(exc.value)
    assert (folder / "two.py").exists()
    assert b.store.get_task(s, t2).status.value == "todo"

    (folder / "draft.txt").write_text("x\n")
    with pytest.raises(Refusal, match=r"uncommitted: draft\.txt"):
        await b.f.start_task(b.diego, s, t2)


async def test_keep_reuses_the_pending_work_in_the_new_task(bench: Bench) -> None:
    b = bench
    s, t2, folder = await _second_task_with_leftover(b)
    await b.f.start_task(b.diego, s, t2, existing_work="keep")
    assert (folder / "two.py").exists()
    await b.f.report_done(b.diego, s, t2, "two")
    assert "integrated" in await b.f.integrate_task(b.sofia, s, t2)
    assert await b.integration.spec_commits(s, "main") == [f"{t2}: Two", "T-01: One"]


async def test_discard_starts_over_from_what_was_integrated(bench: Bench) -> None:
    b = bench
    s, t2, folder = await _second_task_with_leftover(b)
    await b.f.start_task(b.diego, s, t2, existing_work="discard")
    assert not (folder / "two.py").exists() and (folder / "one.py").exists()
    with pytest.raises(Refusal, match="'keep' or 'discard'"):
        await b.f.start_task(b.diego, s, t2, existing_work="maybe")
