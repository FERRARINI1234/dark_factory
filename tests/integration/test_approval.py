"""Approval modes: `owner` waits for the owner's decision; `host` waits for the merge (or the close) on the host."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.api.app import create_app
from dark_factory.cli import app
from dark_factory.domain.models import SpecStatus, TaskStatus
from dark_factory.domain.states import InvalidTransition
from dark_factory.host_svc.base import HostError
from dark_factory.mcp_server.tools import Refusal
from dark_factory.orchestrator.spec_flow import InvalidDecision
from dark_factory.store.factory_store import FactoryStore
from tests.support.bench import Bench
from tests.support.doubles import FakeHost
from tests.support.orchestration import BuildScene, echo


def _mode(b: Bench, mode: str) -> None:
    b.store.save_factory(replace(b.store.load_factory(), approval=mode))
    b.store.commit(f"approval {mode}")


async def _until_reviewer_approved(b: Bench, title: str) -> str:
    s = b.spec(title)
    await b.run(s, b.task(s, "A"), "a.py", "a = 1\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")
    return s


async def test_owner_mode_holds_the_merge_after_the_reviewer(bench: Bench) -> None:
    _mode(bench, "owner")
    s = await _until_reviewer_approved(bench, "Report")
    assert bench.store.get_spec(s).status is SpecStatus.AWAITING_OWNER
    assert "T-01: A" not in bench.remote_log()


async def test_owner_cannot_reject_without_a_reason(bench: Bench) -> None:
    _mode(bench, "owner")
    s = await _until_reviewer_approved(bench, "Report")
    with pytest.raises(InvalidDecision, match="at least one reason"):
        await bench.flow.after_owner_decision(s, False, [" "])


async def test_owner_rejection_becomes_a_task_and_reopens_the_spec(bench: Bench) -> None:
    b = bench
    _mode(b, "owner")
    s = await _until_reviewer_approved(b, "Report")
    created_items = await b.flow.after_owner_decision(s, False, ["the footer is missing the total"])
    t = b.store.get_task(s, created_items[0])
    assert (
        t.title == "Owner: the footer is missing the total" and t.status is TaskStatus.TODO and t.created_by == "owner"
    )
    assert b.store.get_spec(s).status is SpecStatus.IN_PROGRESS


async def test_fix_goes_back_to_the_owner_and_approval_merges(bench: Bench) -> None:
    b = bench
    _mode(b, "owner")
    s = await _until_reviewer_approved(b, "Report")
    (tid,) = await b.flow.after_owner_decision(s, False, ["the footer is missing the total"])
    b.f.assign_task(b.sofia, "Diego", "fix it", s, tid)
    await b.run(s, tid, "footer.py", "total = 1\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.AWAITING_OWNER

    await b.flow.after_owner_decision(s, True, [])
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert b.remote_log()[:2] == [f"{tid}: Owner: the footer is missing the total", "T-01: A"]
    with pytest.raises(InvalidDecision, match="not awaiting the owner"):
        await b.flow.after_owner_decision(s, True, [])


async def test_host_mode_moves_on_when_the_owner_merges_on_the_host(bench: Bench) -> None:
    b = bench
    _mode(b, "host")
    s = await _until_reviewer_approved(b, "Export")
    await b.flow.check_host()
    assert b.store.get_spec(s).status is SpecStatus.AWAITING_OWNER
    with pytest.raises(InvalidDecision, match="'owner' approval mode"):
        await b.flow.after_owner_decision(s, True, [])

    pr = json.loads((b.store.runtime / "prs" / "1.json").read_text())
    subprocess.run(
        ["git", "-C", str(b.remote), "update-ref", "refs/heads/main", f"refs/heads/{pr['branch']}"], check=True
    )
    await b.flow.check_host()

    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.ARCHIVED and spec.pr.status == "merged"
    assert not list((b.store.root / "worktrees").glob(f"*/{s.lower()}"))
    assert (b.store.root / "knowledge" / "history" / f"{s.lower()}.md").exists()


async def test_host_mode_archives_when_the_owner_closes_the_pr(bench: Bench) -> None:
    b = bench
    _mode(b, "host")
    s = await _until_reviewer_approved(b, "Dropped")
    file = b.store.runtime / "prs" / "1.json"
    file.write_text(json.dumps({**json.loads(file.read_text()), "closed": True}))
    await b.flow.check_host()
    spec = b.store.get_spec(s)
    assert spec.status is SpecStatus.ARCHIVED and spec.pr.status == "closed"
    assert "T-01: A" not in b.remote_log()


async def test_decision_through_api_and_cli_without_the_factory_running(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    orch = build_scene(cloned_factory, default=echo).orch
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        assert (await c.post("/api/specs/SPEC-404/approval", json={"approve": True})).status_code == 404
        assert (await c.get("/api/factory")).json()["approval"] == "auto"
    r = CliRunner().invoke(app, ["approve", "SPEC-001", "-f", str(cloned_factory.root)])
    assert r.exit_code == 1 and "must be running" in r.output


async def test_admin_mcp_refuses_a_decision_outside_owner_mode(bench: Bench, build_scene: BuildScene) -> None:
    from dark_factory.admin.factories import token_admin
    from dark_factory.admin.mcp_admin import create_admin_mcp
    from dark_factory.api.app import with_mcp
    from dark_factory.mcp_server.server import create_mcp_server
    from tests.support.orchestration import real_flow
    from tests.support.server import call_tool, running_server

    s = bench.spec("X")
    orch = build_scene(bench.store, default=echo, flow=real_flow).orch
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        url = f"{root}/admin/{token_admin()}"
        error, text = await call_tool(url, "admin_approve_spec", spec_id=s, decision="approve")
        assert error and "'owner' approval mode" in text
        error, text = await call_tool(url, "admin_approve_spec", spec_id=s, decision="maybe")
        assert error and "'approve' or 'reject'" in text


async def test_automatic_merge_failing_on_a_host_error_is_retried_by_the_watchdog(bench: Bench) -> None:
    b = bench
    host = FakeHost(real=b.flow.host, merge_errors=[HostError("503 from the host")])
    b.flow.host = host
    s = await _until_reviewer_approved(b, "Flaky")
    assert b.store.get_spec(s).status is SpecStatus.APPROVED
    assert "503 from the host" in b.mail.messages[-1].text

    await b.flow.check_host()

    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED and "T-01: A" in b.remote_log()


async def test_merge_held_by_a_policy_finishes_when_the_host_merges(bench: Bench) -> None:
    b = bench
    host = FakeHost(real=b.flow.host, merge_blocked=True)
    b.flow.host = host
    s = await _until_reviewer_approved(b, "With policy")
    assert b.store.get_spec(s).status is SpecStatus.AWAITING_POLICY

    await b.flow.check_host()
    assert b.store.get_spec(s).status is SpecStatus.AWAITING_POLICY
    host.fixed_state = "merged"
    await b.flow.check_host()

    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED


async def test_host_mode_with_a_host_error_notifies_the_supervisor_and_keeps_waiting(bench: Bench) -> None:
    b = bench
    _mode(b, "host")
    s = await _until_reviewer_approved(b, "Host down")
    b.flow.host = FakeHost(real=b.flow.host, state_error=HostError("503"))

    await b.flow.check_host()

    assert b.store.get_spec(s).status is SpecStatus.AWAITING_OWNER
    assert "Could not check the PR" in b.mail.messages[-1].text


async def test_repeated_pr_review_is_refused_without_a_new_vote(bench: Bench) -> None:
    b = bench
    _mode(b, "owner")
    s = await _until_reviewer_approved(b, "Repeated")
    with pytest.raises(Refusal, match="not in review"):
        await b.f.review_pr(b.otto, s, "approve", "again")
    with pytest.raises(InvalidTransition, match="no longer in_review"):
        await b.flow.after_pr_review(s, True, "concurrent")
    assert b.store.get_spec(s).status is SpecStatus.AWAITING_OWNER


async def test_owner_rejects_through_the_api_and_each_reason_becomes_a_task(
    build_scene: BuildScene, bench: Bench
) -> None:
    b = bench
    _mode(b, "owner")
    s = await _until_reviewer_approved(b, "Through the API")
    orch = build_scene(b.store, default=echo).orch
    orch.flow = b.flow
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        r = await c.post(f"/api/specs/{s}/approval", json={"approve": False, "reasons": ["the filter is missing"]})
    assert r.status_code == 200 and r.json()["status"] == "in_progress"
    assert b.store.get_task(s, r.json()["tasks"][0]).title == "Owner: the filter is missing"


def test_spec_lock_does_not_depend_on_the_case_of_the_id(bench: Bench) -> None:
    assert bench.flow._lock("spec-001") is bench.flow._lock("SPEC-001")
