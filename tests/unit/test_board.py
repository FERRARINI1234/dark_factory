"""Task board: `build_board` is pure, so each rule is tested with hand-made specs, tasks and events."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dark_factory.admin.board import BoardEntry, Limits, board_text, build_board, duration
from dark_factory.domain.models import Factory, Spec, SpecStatus, Task, TaskStatus
from dark_factory.orchestrator.events import Event
from dark_factory.quality.checks import RunningChecks
from tests.support.team import DIEGO, OTTO, agent

NOW = datetime.fromisoformat("2026-12-24T15:00:00-03:00")
LIMITS = Limits(elapsed_s=2 * 3600, blocked_s=4 * 3600)


def spec(sid: str, status: SpecStatus = SpecStatus.IN_PROGRESS) -> Spec:
    return Spec(sid, f"Title {sid}", status, None, None, NOW - timedelta(days=1), sid.lower())


def task(sid: str, tid: str, status: TaskStatus, assignee: str | None = DIEGO, **fields: Any) -> Task:
    return replace(Task(tid, sid, f"Task {tid}", status, assignee=assignee), **fields)


def ev(sid: str, tid: str, status: str, min_ago: float, action: str | None = None) -> dict[str, Any]:
    at = (NOW - timedelta(minutes=min_ago)).isoformat()
    return {"kind": "task", "at": at, "spec": sid, "task": tid, "status": status, "action": action}


def entry(
    specs: list[Spec],
    tasks: list[Task],
    events: list[dict[str, Any]] | None = None,
    **fields: Any,
) -> BoardEntry:
    base = BoardEntry(
        specs=specs,
        tasks={s.id: [t for t in tasks if t.spec == s.id] for s in specs},
        events={s.id: sorted((e for e in events or [] if e["spec"] == s.id), key=lambda e: e["at"]) for s in specs},
        agents={DIEGO: agent("Diego", DIEGO), OTTO: agent("Otto", OTTO)},
        running_checks={},
        stuck_items=frozenset(),
        limits=LIMITS,
    )
    return replace(base, **fields)


def single(q: Any, status: TaskStatus) -> Any:
    (c,) = q.cards(status)
    return c


# ---------- columns (K1) ----------


def test_each_task_of_open_specs_lands_in_its_status_column() -> None:
    s1, s2 = spec("SPEC-001"), spec("SPEC-002", SpecStatus.PR_OPEN)
    q = build_board(
        entry(
            [s1, s2],
            [
                task("SPEC-001", "T-01", TaskStatus.TODO),
                task("SPEC-001", "T-02", TaskStatus.DOING),
                task("SPEC-002", "T-01", TaskStatus.BLOCKED, blocker="no access"),
                task("SPEC-002", "T-02", TaskStatus.DONE),
            ],
        ),
        NOW,
    )
    assert [st for st, _ in q.columns] == [TaskStatus.TODO, TaskStatus.DOING, TaskStatus.BLOCKED, TaskStatus.DONE]
    assert [(c.spec, c.task) for c in q.cards(TaskStatus.DOING)] == [("SPEC-001", "T-02")]
    assert single(q, TaskStatus.BLOCKED).blocker == "no access"
    assert [s.id for s in q.specs] == ["SPEC-001", "SPEC-002"]


@pytest.mark.parametrize("closed", [SpecStatus.MERGED, SpecStatus.ARCHIVED])
def test_merged_and_archived_specs_are_left_out(closed: SpecStatus) -> None:
    q = build_board(entry([spec("SPEC-001", closed)], [task("SPEC-001", "T-01", TaskStatus.DONE)]), NOW)
    assert q.specs == () and all(c == () for _, c in q.columns)


def test_card_has_assignee_system_and_pending_review() -> None:
    t = task("SPEC-001", "S-01", TaskStatus.DOING, OTTO, system="sync", awaiting_review=True)
    c = single(build_board(entry([spec("SPEC-001")], [t]), NOW), TaskStatus.DOING)
    assert c.assignee is not None and c.assignee.name == "Otto"
    assert c.system == "sync" and c.awaiting_review
    d = c.as_dict()
    assert d["assignee"]["provider"] == "claude" and d["status"] == "doing"


def test_unassigned_task_does_not_break() -> None:
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.TODO, None)]), NOW)
    assert single(q, TaskStatus.TODO).as_dict()["assignee"] is None


# ---------- time in the column (K2) ----------


def test_since_is_when_it_entered_the_current_status_not_creation() -> None:
    events = [ev("SPEC-001", "T-01", "todo", 120, "created"), ev("SPEC-001", "T-01", "doing", 10, "started")]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    assert single(q, TaskStatus.DOING).since == NOW - timedelta(minutes=10)


def test_repeated_events_in_the_same_status_do_not_reset_the_time() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 50, "started"), ev("SPEC-001", "T-01", "doing", 5)]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    assert single(q, TaskStatus.DOING).since == NOW - timedelta(minutes=50)


def test_task_that_left_and_returned_to_doing_counts_from_the_return() -> None:
    events = [
        ev("SPEC-001", "T-01", "doing", 300, "started"),
        ev("SPEC-001", "T-01", "blocked", 200, "blocked"),
        ev("SPEC-001", "T-01", "doing", 30, "started"),
    ]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    c = single(q, TaskStatus.DOING)
    assert c.since == NOW - timedelta(minutes=30) and not c.stalled


def test_events_of_other_tasks_and_other_kinds_are_ignored() -> None:
    events = [
        ev("SPEC-001", "T-02", "doing", 500),
        {"kind": "checks", "at": NOW.isoformat(), "spec": "SPEC-001", "task": "T-01", "ok": True},
    ]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    assert single(q, TaskStatus.DOING).since is None


# ---------- stalled (K3) ----------


def test_doing_past_the_limit_is_stalled_with_the_reason() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 190)]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    c = single(q, TaskStatus.DOING)
    assert c.stalled and c.stalled_reason == "no activity for 3 h 10 min"


def test_doing_below_the_limit_is_not_stalled() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 110)]
    q = build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW)
    assert not single(q, TaskStatus.DOING).stalled


def test_blocked_uses_the_idle_limit_and_can_be_turned_off() -> None:
    events = [ev("SPEC-001", "T-01", "blocked", 5 * 60)]
    tasks = [task("SPEC-001", "T-01", TaskStatus.BLOCKED)]
    assert single(build_board(entry([spec("SPEC-001")], tasks, events), NOW), TaskStatus.BLOCKED).stalled
    no_limit = entry([spec("SPEC-001")], tasks, events, limits=Limits(7200, None))
    assert not single(build_board(no_limit, NOW), TaskStatus.BLOCKED).stalled


def test_todo_and_done_are_never_stalled() -> None:
    events = [ev("SPEC-001", "T-01", "todo", 9000), ev("SPEC-001", "T-02", "done", 9000)]
    tasks = [task("SPEC-001", "T-01", TaskStatus.TODO), task("SPEC-001", "T-02", TaskStatus.DONE)]
    q = build_board(entry([spec("SPEC-001")], tasks, events, stuck_items=frozenset({DIEGO})), NOW)
    assert not single(q, TaskStatus.TODO).stalled and not single(q, TaskStatus.DONE).stalled
    assert not single(q, TaskStatus.DONE).stuck_agent


def test_stuck_assignee_stalls_the_task_even_without_events() -> None:
    q = build_board(
        entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], stuck_items=frozenset({DIEGO})),
        NOW,
    )
    c = single(q, TaskStatus.DOING)
    assert c.stuck_agent and c.stalled_reason == "agent stuck"


def test_stalled_come_first_then_the_oldest() -> None:
    events = [
        ev("SPEC-001", "T-01", "doing", 20),
        ev("SPEC-001", "T-02", "doing", 60),
        ev("SPEC-001", "T-03", "doing", 400),
    ]
    tasks = [task("SPEC-001", f"T-0{i}", TaskStatus.DOING) for i in (1, 2, 3, 4)]
    q = build_board(entry([spec("SPEC-001")], tasks, events), NOW)
    assert [c.task for c in q.cards(TaskStatus.DOING)] == ["T-03", "T-02", "T-01", "T-04"]


def test_limits_derive_from_the_factory_turn_and_idle_settings() -> None:
    f = Factory(root=Path("/tmp/df"), name="f", target_repo="x")
    assert Limits.of_factory(f) == Limits(4 * 1800, 4 * 3600)
    assert Limits.of_factory(replace(f, idle_max_hours=None)).blocked_s is None


# ---------- running checks ----------


def test_running_checks_show_on_the_task_card() -> None:
    q = build_board(
        entry(
            [spec("SPEC-001")],
            [task("SPEC-001", "T-01", TaskStatus.DOING)],
            running_checks={("SPEC-001", "T-01"): "integration-T-01"},
        ),
        NOW,
    )
    assert single(q, TaskStatus.DOING).checks_running == "integration-T-01"


def test_running_checks_enter_on_start_and_leave_on_finish() -> None:
    g = RunningChecks()
    g.listen(Event("checks_started", {"spec": "spec-001", "task": "T-01", "label": "integration-T-01"}))
    g.listen(Event("checks_started", {"spec": "SPEC-001", "task": None, "label": "merge"}))
    assert g.now() == {("SPEC-001", "T-01"): "integration-T-01"}
    g.listen(Event("checks", {"spec": "SPEC-001", "task": "T-01", "label": "integration-T-01", "ok": True}))
    g.listen(Event("checks", {"spec": "SPEC-009", "task": "T-09", "ok": False}))
    assert g.now() == {}


# ---------- text ----------


def test_text_lists_the_columns_and_marks_what_is_stalled() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 190)]
    tasks = [task("SPEC-001", "T-01", TaskStatus.DOING), task("SPEC-001", "T-02", TaskStatus.TODO)]
    q = build_board(entry([spec("SPEC-001")], tasks, events), NOW)
    text = board_text(q.as_dict())
    assert "In progress (1)" in text and "To do (1)" in text
    assert "SPEC-001/T-01 Task T-01 · Diego (claude) · for 3 h 10 min · STALLED: no activity for 3 h 10 min" in text
    assert "To do" not in board_text(q.as_dict(), in_progress_only=True)


def test_empty_board_text() -> None:
    assert "no open specs" in board_text(build_board(entry([], []), NOW).as_dict())


@pytest.mark.parametrize(
    ("s", "text"), [(59, "0 min"), (600, "10 min"), (3600, "1 h"), (5400, "1 h 30 min"), (90000, "1 d 1 h")]
)
def test_readable_duration(s: float, text: str) -> None:
    assert duration(s) == text


def test_recent_return_resets_the_stall_clock_but_not_the_time_in_column() -> None:
    """In progress for 5 h, but returned 10 min ago: in the column for 5 h and not stalled."""
    events = [ev("SPEC-001", "T-01", "doing", 300), ev("SPEC-001", "T-01", "doing", 10, action="returned")]
    c = single(
        build_board(entry([spec("SPEC-001")], [task("SPEC-001", "T-01", TaskStatus.DOING)], events), NOW),
        TaskStatus.DOING,
    )
    assert c.since == NOW - timedelta(minutes=300) and not c.stalled


def test_stuck_agent_only_marks_the_task_in_progress() -> None:
    tasks = [task("SPEC-001", "T-01", TaskStatus.DOING), task("SPEC-001", "T-02", TaskStatus.BLOCKED)]
    events = [ev("SPEC-001", "T-02", "blocked", 10)]
    q = build_board(entry([spec("SPEC-001")], tasks, events, stuck_items=frozenset({DIEGO})), NOW)
    assert single(q, TaskStatus.DOING).stalled_reason == "agent stuck"
    blocked = single(q, TaskStatus.BLOCKED)
    assert not blocked.stuck_agent and not blocked.stalled


# ---------- stalled by the agent activity ----------


def test_recent_turn_of_the_assignee_clears_the_stall() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 190)]
    t = task("SPEC-001", "T-01", TaskStatus.DOING)
    activity = {DIEGO: NOW - timedelta(minutes=20)}
    q = build_board(entry([spec("SPEC-001")], [t], events, activity=activity), NOW)
    assert not single(q, TaskStatus.DOING).stalled


def test_old_turn_of_the_agent_keeps_the_stall_and_the_reason_counts_from_it() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 300)]
    t = task("SPEC-001", "T-01", TaskStatus.DOING)
    activity = {DIEGO: NOW - timedelta(minutes=190), OTTO: NOW}
    q = build_board(entry([spec("SPEC-001")], [t], events, activity=activity), NOW)
    assert single(q, TaskStatus.DOING).stalled_reason == "no activity for 3 h 10 min"


def test_running_checks_are_never_stalled() -> None:
    events = [ev("SPEC-001", "T-01", "doing", 300)]
    t = task("SPEC-001", "T-01", TaskStatus.DOING)
    q = build_board(entry([spec("SPEC-001")], [t], events, running_checks={("SPEC-001", "T-01"): "pytest"}), NOW)
    assert not single(q, TaskStatus.DOING).stalled
