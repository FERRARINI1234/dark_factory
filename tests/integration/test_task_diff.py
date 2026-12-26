"""task_diff: the reviewer sees the assignee's change through the factory, at any isolation level."""

from __future__ import annotations

import pytest

from dark_factory.mcp_server.tools import Refusal
from tests.support.bench import Bench
from tests.support.git import commit_all


async def test_the_reviewer_sees_what_the_branch_adds_and_what_is_not_committed(bench: Bench) -> None:
    b = bench
    s = b.spec("Readme")
    t = b.task(s, "Run line")
    folder = await b.start(s, t)
    commit_all(folder, "README.md", "# demo\n\nRun: python -m demo\n")
    (folder / "draft.txt").write_text("not committed")
    await b.f.report_done(b.diego, s, t, "done")

    diff = await b.f.task_diff(b.sofia, s, t)
    assert "README.md" in diff and "+Run: python -m demo" in diff
    assert "Not committed" in diff and "draft.txt" in diff


async def test_an_empty_branch_says_so_and_others_cannot_see_the_diff(bench: Bench) -> None:
    b = bench
    s = b.spec("Empty")
    t = b.task(s, "Nothing")
    await b.start(s, t)
    assert "adds nothing" in await b.f.task_diff(b.diego, s, t)
    with pytest.raises(Refusal, match="Only the assignee and the reviewer"):
        await b.f.task_diff(b.otto, s, t)
