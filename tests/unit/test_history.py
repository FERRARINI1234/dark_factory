"""Spec history: pure aggregation over the timeline, the tasks and the traces."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from dark_factory.admin.history import OLD_FORMAT_WARNING, HistoryEntry, build_history, history_text
from dark_factory.domain.models import PullRequest, Spec, SpecStatus, Task, TaskStatus
from dark_factory.host_svc.base import commit_url
from tests.support.team import DIEGO, OTTO

START = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
NOW = START + timedelta(hours=8)
PR = "https://github.com/o/r/pull/18"


def at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


def spec(status: SpecStatus = SpecStatus.IN_PROGRESS) -> Spec:
    return Spec("SPEC-012", "Export <b>CSV</b>", status, None, None, START, "spec-012", pr=PullRequest(PR))


def task(tid: str, status: TaskStatus = TaskStatus.DONE, **fields: Any) -> Task:
    return replace(Task(tid, "SPEC-012", f"Task {tid}", status, assignee=DIEGO), **fields)


def ev_task(minutes: float, tid: str, action: str, status: str = "doing") -> dict[str, Any]:
    return {"kind": "task", "at": at(minutes), "spec": "SPEC-012", "task": tid, "action": action, "status": status}


def c(sha: str, tid: str, added: int = 10, removed: int = 2) -> dict[str, Any]:
    return {
        "sha": sha,
        "task": tid,
        "message": f"{tid}: x",
        "author": "Sofia",
        "added": added,
        "removed": removed,
        "files": ["a.py"],
    }


def ev_commit(minutes: float, action: str, commits: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"kind": "commit", "at": at(minutes), "spec": "SPEC-012", "action": action, "commits": commits, **extra}


def ev_checks(minutes: float, tid: str | None, ok: bool) -> dict[str, Any]:
    return {"kind": "checks", "at": at(minutes), "spec": "SPEC-012", "task": tid, "label": "integration", "ok": ok}


def build(events: list[dict[str, Any]], tasks: list[Task] | None = None, **fields: Any) -> dict[str, Any]:
    entry = HistoryEntry(
        spec=spec(),
        tasks=tasks if tasks is not None else [task("T-01")],
        events=events,
        spans=[],
        names={DIEGO: "Diego", OTTO: "Otto"},
    )
    return build_history(replace(entry, **fields), NOW)


def test_return_between_attempts_and_markers_in_order() -> None:
    """L2: created → attempt → returned → attempt → integrated commit. The 1st attempt was returned and stays in the
    list as replaced; the 2nd became the squash and shows up only as a task marker."""
    events = [
        ev_task(0, "T-01", "created", "todo"),
        ev_commit(30, "attempt", [c("aaa1111", "T-01")], task="T-01"),
        ev_task(31, "T-01", "returned"),
        ev_commit(60, "attempt", [c("bbb2222", "T-01")], task="T-01"),
        ev_checks(61, "T-01", True),
        ev_commit(62, "integrated", [c("ccc3333", "T-01")], task="T-01"),
    ]
    d = build(events)
    (t,) = d["tasks"]
    assert [m["kind"] for m in t["markers"]] == ["created", "attempt", "returned", "attempt", "checks_ok", "commit"]
    assert t["summary"] == "1 commit(s) · returned 1x"
    assert d["numbers"]["returns"] == {"total": 1, "tasks": ["T-01"]}
    situation = {x["sha"]: (x["situation"], x["reason"]) for x in d["commits"]}
    assert situation == {"aaa1111": ("replaced", "attempt returned"), "ccc3333": ("current", None)}
    assert d["numbers"]["commits"] == {"current": 1, "replaced": 1, "added": 10, "removed": 2}
    assert [m["sha"] for m in t["markers"] if m["kind"] == "attempt"] == ["aaa1111", "bbb2222"]


def test_failed_checks_and_aborted_checks() -> None:
    """L3: a failure counts; an aborted run counts separately and is not a failure."""
    events = [
        ev_checks(10, "T-01", False),
        {
            "kind": "checks_aborted",
            "at": at(11),
            "spec": "SPEC-012",
            "task": "T-01",
            "label": "integration",
            "error": "CancelledError: ",
        },
        ev_checks(20, "T-01", True),
        ev_checks(30, None, True),
    ]
    d = build(events)
    assert d["numbers"]["checks"] == {"ok": 2, "failed": 1, "aborted": 1}
    assert [m["kind"] for m in d["tasks"][0]["markers"]] == ["checks_failed", "checks_aborted", "checks_ok"]


def test_rebase_changes_the_shas_and_the_merge_closes_the_spec() -> None:
    events = [
        ev_commit(10, "integrated", [c("aaa", "T-01")], task="T-01"),
        ev_commit(20, "integrated", [c("bbb", "T-02")], task="T-02"),
        ev_commit(30, "synced", [c("aaa2", "T-01"), c("bbb2", "T-02")]),
        {"kind": "spec", "at": at(40), "spec": "SPEC-012", "status": "pr_open", "pr": PR},
        {"kind": "review", "at": at(50), "spec": "SPEC-012", "decision": "request_changes", "reviewer": OTTO},
        {"kind": "review", "at": at(60), "spec": "SPEC-012", "decision": "approve", "reviewer": OTTO},
        ev_commit(70, "merged", [c("aaa2", "T-01"), c("bbb2", "T-02")], merge_sha="mmm9999"),
        {"kind": "spec", "at": at(70), "spec": "SPEC-012", "status": "merged", "pr": PR},
    ]
    d = build(events, [task("T-01"), task("T-02")], spec=spec(SpecStatus.ARCHIVED))
    current = [x["sha"] for x in d["commits"] if x["situation"] == "current"]
    assert current == ["aaa2", "bbb2"]
    assert {x["reason"] for x in d["commits"] if x["situation"] == "replaced"} == {"rewritten by the sync"}
    assert d["commits"][2]["url"] == "https://github.com/o/r/commit/aaa2" and d["commits"][0]["url"] is None
    assert d["merge_sha"] == "mmm9999" and d["closed"] and d["numbers"]["duration_s"] == 70 * 60
    assert [et["name"] for et in d["stages"]] == ["Request", "Sync", "PR #18", "Review", "Merge"]
    review = d["stages"][3]
    assert review["note"] == "1 change request(s)" and review["alert"]
    assert d["stages"][-1]["note"] == "mmm9999"[:7]


def test_spec_in_progress_lasts_until_now() -> None:
    """L5."""
    d = build([ev_task(5, "T-01", "created", "todo")], [task("T-01", TaskStatus.DOING)])
    assert not d["closed"] and d["end"] == NOW.isoformat() and d["numbers"]["duration_s"] == 8 * 3600
    assert d["notice"] is None


def test_old_spec_without_recorded_commits_warns() -> None:
    """L6: a task done and no commit event: a notice, and everything else complete."""
    d = build([ev_task(5, "T-01", "created", "todo"), ev_task(50, "T-01", "integrated", "done")])
    assert d["notice"] == OLD_FORMAT_WARNING and d["commits"] == [] and d["numbers"]["tasks"]["work"] == 1


def test_attempt_still_under_review_is_pending() -> None:
    d = build([ev_commit(10, "attempt", [c("aaa", "T-01")], task="T-01")], [task("T-01", TaskStatus.DOING)])
    assert d["commits"][0]["situation"] == "pending"


def test_cost_per_task_adds_up_to_the_total() -> None:
    spans = [
        {"at": at(1), "task": "T-01", "cost_usd": 0.3},
        {"at": at(2), "task": "T-02", "cost_usd": 0.6},
        {"at": at(3), "cost_usd": 0.1},
    ]
    d = build([], [task("T-01"), task("T-02")], spans=spans)
    cost = d["numbers"]["cost"]
    assert cost["total_usd"] == 1.0 and cost["without_task_usd"] == 0.1
    assert cost["largest"]["task"] == "T-02" and round(cost["largest"]["fraction"], 2) == 0.6
    assert round(sum(t["cost_usd"] for t in d["tasks"]) + cost["without_task_usd"], 6) == cost["total_usd"]


def test_stages_tasks_sync_with_conflict_qa_and_owner() -> None:
    tasks = [task("T-01"), task("T-02", assignee=OTTO), task("T-03", system="sync")]
    events = [
        ev_task(5, "T-01", "created", "todo"),
        ev_task(90, "T-02", "integrated", "done"),
        {"kind": "qa", "at": at(100), "spec": "SPEC-012", "decision": "reject", "reasons": ["x"]},
        {"kind": "qa", "at": at(110), "spec": "SPEC-012", "decision": "approve"},
        {"kind": "approval", "at": at(120), "spec": "SPEC-012", "decision": "approve"},
    ]
    names = [(et["name"], et["note"], et["alert"]) for et in build(events, tasks)["stages"]]
    assert names == [
        ("Request", "", False),
        ("Tasks", "2 task(s), 2 agent(s)", False),
        ("Sync", "conflict resolved", True),
        ("QA", "rejected 1x, then approved", True),
        ("Owner", "approved", False),
    ]


def test_text_summarizes_numbers_tasks_and_commits() -> None:
    events = [
        ev_commit(30, "attempt", [c("aaa1111", "T-01")], task="T-01"),
        ev_task(31, "T-01", "returned"),
        ev_commit(62, "integrated", [c("ccc3333", "T-01")], task="T-01"),
    ]
    text = history_text(build(events))
    assert "SPEC-012 · Export <b>CSV</b>" in text and "Commits: 1 (+10 -2), 1 replaced" in text
    assert "aaa1111 T-01 T-01: x (+10 -2) [replaced: attempt returned]" in text
    assert "Duration: 8 h 00 (in progress)" in text


def test_commit_url_by_host() -> None:
    assert commit_url(PR, "abc") == "https://github.com/o/r/commit/abc"
    azure = "https://dev.azure.com/org/proj/_git/repo/pullrequest/7"
    assert commit_url(azure, "abc") == "https://dev.azure.com/org/proj/_git/repo/commit/abc"
    assert commit_url("local://pr/1", "abc") is None and commit_url(None, "abc") is None


def test_attempt_pointing_to_a_current_commit_stays_in_the_list() -> None:
    """If a recorded attempt is the integrated commit of another task, it stays current and visible."""
    events = [
        ev_commit(10, "integrated", [c("aaa", "T-01")], task="T-01"),
        ev_commit(20, "attempt", [c("aaa", "T-02")], task="T-02"),
        ev_commit(30, "integrated", [c("bbb", "T-02")], task="T-02"),
    ]
    d = build(events, [task("T-01"), task("T-02")])
    assert [(x["sha"], x["situation"]) for x in d["commits"]] == [("aaa", "current"), ("bbb", "current")]


def test_new_attempt_without_a_return_has_a_reason() -> None:
    events = [
        ev_commit(10, "attempt", [c("aaa", "T-01")], task="T-01"),
        ev_commit(20, "attempt", [c("bbb", "T-01")], task="T-01"),
    ]
    d = build(events, [task("T-01", TaskStatus.DOING)])
    assert [(x["situation"], x["reason"]) for x in d["commits"]] == [
        ("replaced", "new attempt"),
        ("pending", None),
    ]


def test_old_spec_with_a_sync_task_and_no_events_does_not_break() -> None:
    d = build([], [task("T-01"), task("T-02", system="sync")])
    assert [et["name"] for et in d["stages"]] == ["Request"] and d["notice"] == OLD_FORMAT_WARNING


def test_trace_links_task_to_commit_and_pr() -> None:
    events = [
        ev_commit(10, "attempt", [c("aaa1111", "T-01")], task="T-01"),
        ev_task(20, "T-01", "returned"),
        ev_commit(30, "integrated", [c("bbb2222", "T-01")], task="T-01"),
        ev_commit(40, "integrated", [c("ccc3333", "T-02")], task="T-02"),
        ev_commit(50, "synced", [c("ddd4444", "T-01"), c("eee5555", "T-02")]),
        ev_commit(60, "attempt", [c("fff6666", "T-03")], task="T-03"),
    ]
    tasks = [task("T-01"), task("T-02"), task("T-03", TaskStatus.DOING), task("T-04", TaskStatus.TODO)]
    tasks.append(task("T-05", system="sync"))
    r = build(events, tasks)["trace"]
    assert r["pr"] == {"url": PR, "number": "18", "status": None}
    assert [(t["id"], [x["short"] for x in t["commits"]], t["returns"]) for t in r["tasks"]] == [
        ("T-01", ["ddd4444"], 1),
        ("T-02", ["eee5555"], 0),
        ("T-03", ["fff6666"], 0),
        ("T-04", [], 0),
    ]
    assert r["tasks"][2]["commits"][0]["situation"] == "pending"
    assert "└─ PR #18" in history_text(build(events, tasks))
