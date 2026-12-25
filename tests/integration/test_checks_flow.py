"""Checks in the spec flow: integration checks return the task; merge checks become a fix task before the PR."""

from __future__ import annotations

from dataclasses import replace

from dark_factory.domain.models import Checks, SpecStatus, TaskStatus
from dark_factory.mcp_server.tools import MERGE_CHECKS
from tests.support.bench import Bench
from tests.support.git import commit_all

BROKEN = 'if [ -f broken.txt ]; then echo "FAILED: broken.txt exists"; exit 1; fi; echo ok'


def _checks(b: Bench, checks: Checks) -> None:
    b.store.save_factory(replace(b.store.load_factory(), checks=checks))
    b.store.commit("checks")


async def test_failing_integration_checks_return_the_task_and_the_fix_integrates(bench: Bench) -> None:
    """Nothing from the task reaches the integration while the checks fail; Diego gets the checks output."""
    b = bench
    _checks(b, Checks(BROKEN, merge=False))
    s = b.spec("Checks")
    t = b.task(s, "Breaks")
    answer = await b.run(s, t, "broken.txt", "x\n")

    assert "returned to Diego" in answer
    task = b.store.get_task(s, t)
    assert task.status is TaskStatus.DOING and not task.awaiting_review
    notice = b.mail.messages[-1]
    assert notice.recipient == b.diego.uuid and "FAILED: broken.txt exists" in notice.text
    assert await b.integration.spec_commits(s, "main") == []
    integration = b.worktrees.folder(s, "integration")
    assert not (integration / "broken.txt").exists()

    executor = b.owner_worktree(s)
    (executor / "broken.txt").unlink()
    commit_all(executor, "fixed.py", "ok = True\n", "fix")
    await b.f.report_done(b.diego, s, t, "fixed")
    assert "integrated" in (await b.f.integrate_task(b.sofia, s, t)).lower()

    assert await b.integration.spec_commits(s, "main") == [f"{t}: Breaks"]
    logs = sorted((b.store.runtime / "checks" / s.lower()).glob(f"integration-{t}-*.log"))
    assert len(logs) == 2


async def test_failing_merge_checks_become_a_task_and_the_fix_unblocks_the_merge(bench: Bench) -> None:
    """The checks only fail with the spec combined with an external commit: only the merge can catch it."""
    b = bench
    _checks(
        b,
        Checks(
            "if [ -f a.py ] && [ -f external.py ]; then echo 'a.py and external.py together'; exit 1; fi",
            integration=False,
        ),
    )
    s = b.spec("Merge")
    await b.run(s, b.task(s, "A"), "a.py", "a = 1\n")
    assert b.store.get_spec(s).status is SpecStatus.IN_REVIEW

    b.external_commit("external.py", "x = 1\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")

    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.IN_PROGRESS and spec.pr.status != "merged"
    fix = next(t for t in b.store.list_tasks(s) if t.system == MERGE_CHECKS)
    assert fix.status is TaskStatus.TODO
    assert "a.py and external.py together" in b.mail.messages[-1].text
    assert b.remote_log()[0] == "external: external.py"  # nothing from the spec reached main

    b.f.assign_task(b.sofia, "Diego", "fix it", s, fix.id)
    folder = await b.start(s, fix.id)
    (folder / "a.py").unlink()
    commit_all(folder, "b.py", "b = 1\n", "fix")
    await b.f.report_done(b.diego, s, fix.id, "a.py became b.py")
    await b.f.integrate_task(b.sofia, s, fix.id)

    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert b.remote_log()[:2] == [f"{fix.id}: Fix the merge checks failure", "T-01: A"]
