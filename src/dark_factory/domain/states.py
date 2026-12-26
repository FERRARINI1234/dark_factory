from __future__ import annotations

from collections.abc import Iterable

from dark_factory.domain.models import SpecStatus, Task, TaskStatus


class InvalidTransition(Exception):
    pass


_TASK: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.TODO: frozenset({TaskStatus.DOING}),
    TaskStatus.DOING: frozenset({TaskStatus.BLOCKED, TaskStatus.DONE}),
    TaskStatus.BLOCKED: frozenset({TaskStatus.DOING}),
    TaskStatus.DONE: frozenset(),
}

_SPEC: dict[SpecStatus, frozenset[SpecStatus]] = {
    SpecStatus.DRAFT: frozenset({SpecStatus.IN_PROGRESS}),
    SpecStatus.IN_PROGRESS: frozenset({SpecStatus.STUCK, SpecStatus.TASKS_DONE}),
    SpecStatus.STUCK: frozenset({SpecStatus.IN_PROGRESS}),
    SpecStatus.TASKS_DONE: frozenset({SpecStatus.IN_QA, SpecStatus.PR_OPEN, SpecStatus.IN_PROGRESS}),
    SpecStatus.IN_QA: frozenset({SpecStatus.PR_OPEN, SpecStatus.IN_PROGRESS}),
    SpecStatus.PR_OPEN: frozenset({SpecStatus.IN_REVIEW}),
    SpecStatus.IN_REVIEW: frozenset({SpecStatus.APPROVED, SpecStatus.CHANGES_REQUESTED}),
    SpecStatus.CHANGES_REQUESTED: frozenset({SpecStatus.IN_PROGRESS}),
    SpecStatus.APPROVED: frozenset(
        {SpecStatus.MERGED, SpecStatus.AWAITING_POLICY, SpecStatus.IN_PROGRESS, SpecStatus.AWAITING_OWNER}
    ),
    SpecStatus.AWAITING_OWNER: frozenset(
        {
            SpecStatus.MERGED,
            SpecStatus.AWAITING_POLICY,
            SpecStatus.IN_PROGRESS,
            SpecStatus.CHANGES_REQUESTED,
            SpecStatus.ARCHIVED,
        }
    ),
    SpecStatus.AWAITING_POLICY: frozenset({SpecStatus.MERGED, SpecStatus.ARCHIVED}),
    SpecStatus.MERGED: frozenset({SpecStatus.ARCHIVED}),
    SpecStatus.ARCHIVED: frozenset(),
}


def validate_task_transition(task: Task, new: TaskStatus) -> None:
    if new not in _TASK[task.status]:
        raise InvalidTransition(f"{task.id}: {task.status} → {new} is not allowed")
    if new is TaskStatus.DONE and not task.commit and not task.without_changes:
        raise InvalidTransition(f"{task.id}: moves to done only with the integrated commit")
    if new is TaskStatus.BLOCKED and not task.blocker:
        raise InvalidTransition(f"{task.id}: blocking requires a reason")


def validate_spec_transition(current: SpecStatus, new: SpecStatus) -> None:
    if new not in _SPEC[current]:
        raise InvalidTransition(f"spec: {current} → {new} is not allowed")


def status_from_spec(current: SpecStatus, tasks: Iterable[Task]) -> SpecStatus:
    """The status the spec should take given its tasks, while the spec is running."""
    if current not in (SpecStatus.IN_PROGRESS, SpecStatus.STUCK):
        return current
    task_list = list(tasks)
    if not task_list:
        return SpecStatus.IN_PROGRESS
    if any(t.status is TaskStatus.BLOCKED for t in task_list):
        return SpecStatus.STUCK
    if all(t.status is TaskStatus.DONE for t in task_list):
        return SpecStatus.TASKS_DONE
    return SpecStatus.IN_PROGRESS
