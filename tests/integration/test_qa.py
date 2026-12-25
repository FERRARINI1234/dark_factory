"""QA step before the PR: a command alone is a check; with a QA agent, the agent approves or rejects."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.domain.models import SpecStatus, TaskStatus
from dark_factory.mcp_server.tools import QA_SMOKE, Refusal
from tests.support.bench import Bench
from tests.support.git import commit_all
from tests.support.team import RAFA, SOFIA, agent

SMOKE = 'if [ -f broken.txt ]; then echo "SMOKE FAILED"; exit 1; fi; echo smoke ok'


def _qa(b: Bench, *, qa_agent: bool, command: str | None = SMOKE) -> None:
    if qa_agent:
        b.store.save_agent(agent("Rafa", RAFA, SOFIA, title="QA"))
    b.store.save_factory(replace(b.store.load_factory(), qa=RAFA if qa_agent else None, qa_command=command))
    b.store.commit("qa")


async def test_rejection_becomes_tasks_and_approval_opens_the_pr(bench: Bench) -> None:
    b = bench
    _qa(b, qa_agent=True)
    rafa = b.store.get_agent(RAFA)
    s = b.spec("Login")
    await b.run(s, b.task(s, "Screen"), "login.py", "x = 1\n")

    assert b.store.get_spec(s).status is SpecStatus.IN_QA and not b.store.get_spec(s).pr.url
    notice = b.mail.messages[-1]
    assert notice.recipient == RAFA and "qa_approve" in notice.text and "smoke ok" in notice.text
    with pytest.raises(Refusal, match="QA agent"):
        await b.f.qa_approve(b.sofia, s)
    with pytest.raises(Refusal, match="at least one reason"):
        await b.f.qa_reject(rafa, s, ["  "])

    answer = await b.f.qa_reject(rafa, s, ["password shows up in the log", "button without a label"])

    fixes = [t for t in b.store.list_tasks(s) if t.created_by == RAFA]
    assert [t.title for t in fixes] == ["QA: password shows up in the log", "QA: button without a label"]
    assert all(t.status is TaskStatus.TODO and t.assignee is None for t in fixes)
    assert all(t.id in answer for t in fixes)
    assert b.store.get_spec(s).status is SpecStatus.IN_PROGRESS
    assert b.mail.messages[-1].recipient == SOFIA and "QA rejected" in b.mail.messages[-1].text

    for i, t in enumerate(fixes):
        b.f.assign_task(b.sofia, "Diego", "fix it", s, t.id)
        await b.run(s, t.id, f"fix{i}.py", "ok = 1\n")
    assert b.store.get_spec(s).status is SpecStatus.IN_QA

    await b.f.qa_approve(rafa, s, "all good")
    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.IN_REVIEW and spec.pr.url
    with pytest.raises(Refusal, match="not in QA"):
        await b.f.qa_approve(rafa, s)


async def test_qa_command_alone_is_a_check_before_the_pr(bench: Bench) -> None:
    b = bench
    _qa(b, qa_agent=False)
    s = b.spec("Smoke")
    await b.run(s, b.task(s, "Breaks"), "broken.txt", "x\n")

    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.IN_PROGRESS and not spec.pr.url
    fix = next(t for t in b.store.list_tasks(s) if t.system == QA_SMOKE)
    assert "SMOKE FAILED" in b.mail.messages[-1].text

    b.f.assign_task(b.sofia, "Diego", "fix it", s, fix.id)
    folder = await b.start(s, fix.id)
    (folder / "broken.txt").unlink()
    commit_all(folder, "fixed.py", "ok = 1\n", "fix")
    await b.f.report_done(b.diego, s, fix.id, "fixed")
    await b.f.integrate_task(b.sofia, s, fix.id)
    assert b.store.get_spec(s).status is SpecStatus.IN_REVIEW


async def test_qa_agent_cannot_be_dismissed(bench: Bench) -> None:
    b = bench
    _qa(b, qa_agent=True, command=None)
    with pytest.raises(Refusal, match="reviewer or QA"):
        await b.f.dismiss_agent(b.sofia, "Rafa", "not needed")
