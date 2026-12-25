"""Task and spec transition rules, and the spec status derived from its tasks."""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dark_factory.domain.models import SpecStatus, Task, TaskStatus
from dark_factory.domain.states import (
    InvalidTransition,
    status_from_spec,
    validate_spec_transition,
    validate_task_transition,
)


def _task(status: TaskStatus, **kw: object) -> Task:
    return replace(Task(id="T-01", spec="SPEC-001", title="x", status=status), **kw)  # type: ignore[arg-type]


def test_task_moves_to_done_only_with_a_commit() -> None:
    with pytest.raises(InvalidTransition, match="commit"):
        validate_task_transition(_task(TaskStatus.DOING), TaskStatus.DONE)
    validate_task_transition(_task(TaskStatus.DOING, commit="abc"), TaskStatus.DONE)


def test_task_is_blocked_only_with_a_reason() -> None:
    with pytest.raises(InvalidTransition, match="requires a reason"):
        validate_task_transition(_task(TaskStatus.DOING), TaskStatus.BLOCKED)
    validate_task_transition(_task(TaskStatus.DOING, blocker="no access"), TaskStatus.BLOCKED)


def test_todo_task_cannot_jump_straight_to_done() -> None:
    with pytest.raises(InvalidTransition):
        validate_task_transition(_task(TaskStatus.TODO, commit="abc"), TaskStatus.DONE)


@given(st.sampled_from(list(TaskStatus)))
def test_done_task_never_leaves_done(new: TaskStatus) -> None:
    with pytest.raises(InvalidTransition):
        validate_task_transition(_task(TaskStatus.DONE, commit="abc", blocker="x"), new)


def test_spec_opens_a_pr_only_after_its_tasks_are_done() -> None:
    with pytest.raises(InvalidTransition):
        validate_spec_transition(SpecStatus.IN_PROGRESS, SpecStatus.PR_OPEN)
    validate_spec_transition(SpecStatus.TASKS_DONE, SpecStatus.PR_OPEN)


def test_spec_is_merged_only_after_approval() -> None:
    with pytest.raises(InvalidTransition):
        validate_spec_transition(SpecStatus.IN_REVIEW, SpecStatus.MERGED)
    validate_spec_transition(SpecStatus.APPROVED, SpecStatus.MERGED)


def test_spec_completes_when_all_tasks_are_done() -> None:
    done = [_task(TaskStatus.DONE, commit="a"), _task(TaskStatus.DONE, commit="b")]
    assert status_from_spec(SpecStatus.IN_PROGRESS, done) is SpecStatus.TASKS_DONE
    partial = [*done, _task(TaskStatus.DOING)]
    assert status_from_spec(SpecStatus.IN_PROGRESS, partial) is SpecStatus.IN_PROGRESS


def test_blocked_task_makes_the_spec_stuck_and_unblocking_frees_it() -> None:
    tasks = [_task(TaskStatus.DONE, commit="a"), _task(TaskStatus.BLOCKED, blocker="x")]
    assert status_from_spec(SpecStatus.IN_PROGRESS, tasks) is SpecStatus.STUCK
    unstuck = [_task(TaskStatus.DONE, commit="a"), _task(TaskStatus.DOING)]
    assert status_from_spec(SpecStatus.STUCK, unstuck) is SpecStatus.IN_PROGRESS


def test_spec_without_tasks_does_not_complete() -> None:
    assert status_from_spec(SpecStatus.IN_PROGRESS, []) is SpecStatus.IN_PROGRESS


def test_spec_outside_execution_does_not_change_with_its_tasks() -> None:
    done = [_task(TaskStatus.DONE, commit="a")]
    assert status_from_spec(SpecStatus.PR_OPEN, done) is SpecStatus.PR_OPEN
