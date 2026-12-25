"""History through the API, on the real flow (bench): commits linked to the right task that survive the merge."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.api.app import create_app, with_mcp
from dark_factory.cli import app
from dark_factory.domain.models import SpecStatus
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.telemetry.timeline import Timeline
from tests.support.bench import Bench
from tests.support.git import git
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server


@pytest.fixture
async def b(bench: Bench) -> Bench:
    """SPEC-001 with three integrated tasks; the PR opens by itself after the last one."""
    bench.flow.events.listen(Timeline(bench.store.runtime).write)
    s = bench.spec("Export <img src=x onerror=alert(1)>")
    for title, file in (("Service", "service.py"), ("Route", "route.py"), ("Docs", "docs.md")):
        await bench.run(s, bench.task(s, title), file, "x = 1\ny = 2\n")
    return bench


@pytest.fixture
def orch(b: Bench, build_scene: BuildScene) -> Orchestrator:
    return build_scene(b.store, default=echo).orch


@pytest.fixture
async def api(orch: Orchestrator) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(orch)), base_url="http://t") as c:
        yield c


def _current(d: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c["task"], c["sha"]) for c in d["commits"] if c["situation"] == "current"]


async def test_three_merged_tasks_match_the_main_git_log(b: Bench, api: httpx.AsyncClient) -> None:
    """L1 and L4: before and after the merge (worktrees removed) the history shows the same commits, equal to the
    ones on main that carry the spec trailer."""
    before = (await api.get("/api/specs/spec-001/history")).json()
    assert [t for t, _ in _current(before)] == ["T-01", "T-02", "T-03"] and not before["closed"]

    await b.f.review_pr(b.otto, "SPEC-001", "approve", "ok")
    assert b.store.get_spec("SPEC-001").status is SpecStatus.ARCHIVED
    after = (await api.get("/api/specs/SPEC-001/history")).json()

    on_main = git(b.remote, "log", "--reverse", "--format=%H", "--grep", "^Factory-Spec: SPEC-001$", "main").split()
    assert [sha for _, sha in _current(after)] == on_main
    assert _current(after) == _current(before)
    assert after["closed"] and after["merge_sha"] == on_main[-1]
    assert after["numbers"]["commits"]["current"] == 3 and after["numbers"]["commits"]["added"] == 6
    assert [et["name"] for et in after["stages"]][-1] == "Merge"
    assert all(len(t["markers"]) >= 4 for t in after["tasks"])  # created, started, attempt, commit (+ checks)
    history = (b.store.root / "knowledge" / "history" / "spec-001.md").read_text(encoding="utf-8")
    for tid, sha in zip(["T-01", "T-02", "T-03"], on_main, strict=True):
        assert re.search(rf"^- {tid} .* · commit `{sha[:12]}`$", history, re.M), history
    assert f"(merge `{on_main[-1][:12]}`)" in history
    trace = after["trace"]
    assert trace["pr"]["status"] == "merged" and trace["merge_sha"] == on_main[-1]
    assert [(t["id"], [c["sha"] for c in t["commits"]]) for t in trace["tasks"]] == [
        (tid, [sha]) for tid, sha in zip(["T-01", "T-02", "T-03"], on_main, strict=True)
    ]


async def test_missing_spec_is_404(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/specs/SPEC-999/history")).status_code == 404


# ---------- CLI and admin MCP ----------


def test_cli_spec_history(b: Bench) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["spec", "history", "spec-001", "-f", str(b.store.root)])
    assert r.exit_code == 0, r.output
    assert "Commits: 3 (+6 -0), 0 replaced" in r.output and "T-02 Route" in r.output
    r = runner.invoke(app, ["spec", "history", "SPEC-001", "-f", str(b.store.root), "--json"])
    assert json.loads(r.output)["numbers"]["commits"]["current"] == 3
    r = runner.invoke(app, ["spec", "history", "SPEC-999", "-f", str(b.store.root)])
    assert r.exit_code == 1


async def test_mcp_admin_spec_history(orch: Orchestrator) -> None:
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_spec_history", spec_id="spec-001")
        assert not error and "Tasks: 3 work" in text and "Commits:" in text
        error, text = await call_tool(f"{root}/admin/{token_admin()}", "admin_spec_history", spec_id="SPEC-9")
        assert error
