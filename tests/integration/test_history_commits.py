"""History: commits are recorded on the timeline while git still has them (attempt, integration, sync and merge),
because after the merge the spec's worktrees and branches are deleted."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dark_factory.domain.models import PullRequest, SpecStatus
from dark_factory.git_svc.integration import read_log
from dark_factory.host_svc.base import HostPR
from dark_factory.telemetry.timeline import Timeline
from tests.support.bench import Bench
from tests.support.git import commit_all, git


@pytest.fixture
def b(bench: Bench) -> Bench:
    bench.flow.events.listen(Timeline(bench.store.runtime).write)
    return bench


def _commits(b: Bench, spec_id: str) -> list[dict[str, Any]]:
    return [ev for ev in Timeline(b.store.runtime).of_spec(spec_id) if ev["kind"] == "commit"]


async def test_attempt_and_integration_record_sha_author_lines_and_files(b: Bench) -> None:
    s = b.spec("Export")
    t = b.task(s, "Service")
    folder = await b.start(s, t)
    commit_all(folder, "service.py", "a = 1\nb = 2\n", "wip 1")
    commit_all(folder, "test_service.py", "c = 3\n", "wip 2")
    await b.f.report_done(b.diego, s, t, "done")
    await b.f.integrate_task(b.sofia, s, t)

    attempt, integrated = _commits(b, s)
    assert attempt["action"] == "attempt" and attempt["task"] == t
    (c,) = attempt["commits"]
    assert c["task"] == t and c["added"] == 3 and sorted(c["files"]) == ["service.py", "test_service.py"]
    assert c["sha"] == git(folder, "rev-parse", "HEAD").strip()

    assert integrated["action"] == "integrated"
    (i,) = integrated["commits"]
    assert i["task"] == t and i["message"] == f"{t}: Service" and i["author"].startswith("Sofia")
    assert i["added"] == 3 and i["removed"] == 0
    assert i["sha"] == b.store.get_task(s, t).commit
    message = git(b.worktrees.folder(s, "integration"), "log", "-1", "--format=%B")
    assert f"Factory-Spec: {s}" in message


async def test_rebase_records_the_snapshot_with_the_new_shas(b: Bench) -> None:
    s = b.spec("Two")
    t1, t2 = b.task(s, "One"), b.task(s, "Two")
    await b.run(s, t1, "one.py", "one = 1\n")
    old_value = b.store.get_task(s, t1).commit
    b.external_commit("external.py")
    await b.run(s, t2, "two.py", "two = 2\n")  # the last integration opens the PR, which syncs first

    sync = [ev for ev in _commits(b, s) if ev["action"] == "synced"]
    assert sync, "the rebase should have recorded a snapshot"
    snapshot = sync[-1]["commits"]
    assert [c["task"] for c in snapshot] == [t1, t2]
    assert snapshot[0]["sha"] != old_value


async def test_merge_records_the_final_snapshot_before_deleting_the_worktrees(b: Bench) -> None:
    s = b.spec("Single")
    await b.run(s, b.task(s, "One"), "one.py", "one = 1\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert not b.worktrees.folder(s, "integration").exists()

    final = _commits(b, s)[-1]
    assert final["action"] == "merged"
    head_main = git(b.remote, "rev-parse", "main").strip()
    assert [c["sha"] for c in final["commits"]] == [head_main]
    assert final["merge_sha"] == head_main  # local host: fast-forward, no merge commit


async def test_no_base_change_records_no_repeated_snapshot(b: Bench) -> None:
    s = b.spec("Quiet")
    await b.run(s, b.task(s, "One"), "one.py", "one = 1\n")
    assert [ev["action"] for ev in _commits(b, s)] == ["attempt", "integrated"]


def test_read_log_handles_binary_files_and_commits_without_trailer() -> None:
    output = "\x1eabc\x1fDiego\x1fT-01: x\x1fT-01\n\n1\t2\ta.py\n-\t-\tlogo.png\n\x1edef\x1fAna\x1fwip\x1f\n"
    a, d = read_log(output)
    assert (a.sha, a.task, a.added, a.removed, a.files) == ("abc", "T-01", 1, 2, ("a.py", "logo.png"))
    assert d.task is None and d.files == ()


async def test_reporting_without_a_new_commit_records_no_attempt(b: Bench) -> None:
    """Without a commit beyond the integration, the executor's HEAD is an integrated commit: nothing to record."""
    s = b.spec("No commit")
    t = b.task(s, "Nothing")
    await b.start(s, t)
    await b.f.report_done(b.diego, s, t, "done")
    assert _commits(b, s) == []


async def test_failure_to_read_the_commits_does_not_block_the_merge(b: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    s = b.spec("Merge anyway")
    await b.run(s, b.task(s, "One"), "one.py", "one = 1\n")

    async def breaks(spec_id: str) -> list[object]:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "odd output")

    monkeypatch.setattr(b.integration, "registered_items", breaks)
    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED
    assert all(ev["action"] != "merged" for ev in _commits(b, s))


def test_read_log_with_several_factory_task_trailers_keeps_the_first() -> None:
    (c,) = read_log("\x1eabc\x1fDiego\x1fx\x1fT-01,T-02\n")
    assert c.task == "T-01"


class SquashingHost:
    """Wraps the local host but merges like GitHub's "Squash and merge": one new commit on the base branch."""

    def __init__(self, real: HostPR, remote: Path, work: Path) -> None:
        self.real, self.remote, self.work = real, remote, work
        self.name = "squash"
        self.squash_sha: str | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    async def merge(self, pr: PullRequest) -> bool:
        git(self.work.parent, "clone", "-q", str(self.remote), str(self.work))
        branch = git(self.work, "branch", "-r", "--format=%(refname:short)").split()
        spec_branch = next(b for b in branch if "integration" in b)
        git(self.work, "merge", "-q", "--squash", spec_branch)
        git(self.work, "-c", "user.name=Host", "-c", "user.email=host@example.com", "commit", "-q", "-m", "squash")
        git(self.work, "push", "-q", "origin", "HEAD:main")
        self.squash_sha = git(self.work, "rev-parse", "HEAD").strip()
        return True

    async def merge_commit(self, pr: PullRequest) -> str | None:
        return self.squash_sha


async def test_a_squash_merge_takes_the_merge_commit_from_the_host(b: Bench) -> None:
    host = SquashingHost(b.flow.host, b.remote, b.tmp / "host-clone")
    b.flow.host = host
    s = b.spec("Squashed")
    t = b.task(s, "One")
    await b.run(s, t, "one.py", "one = 1\n")
    await b.f.review_pr(b.otto, s, "approve", "ok")
    assert b.store.get_spec(s).status is SpecStatus.ARCHIVED

    final = _commits(b, s)[-1]
    assert final["action"] == "merged" and final["squashed"] is True
    assert final["merge_sha"] == host.squash_sha == git(b.remote, "rev-parse", "main").strip()
    assert [c["task"] for c in final["commits"]] == [t]
    note = (b.store.root / "knowledge" / "history" / f"{s.lower()}.md").read_text()
    assert f"merge `{host.squash_sha[:12]}`" in note and "squashed the PR" in note
