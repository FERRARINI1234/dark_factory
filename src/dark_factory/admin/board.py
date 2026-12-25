"""Task board: every task of the open specs, by status, with time in the column and what is stalled.

`build_board` is pure (it receives everything, including `now`); `read_board` reads the factory files and calls it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from dark_factory.domain.models import Agent, Factory, Spec, SpecStatus, Task, TaskStatus
from dark_factory.orchestrator.session_state import SessionStates
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.timeline import Timeline, last_turn_by_agent

CLOSED_STATES = frozenset({SpecStatus.MERGED, SpecStatus.ARCHIVED})
ORDER = (TaskStatus.TODO, TaskStatus.DOING, TaskStatus.BLOCKED, TaskStatus.DONE)
LABELS = {
    TaskStatus.TODO: "To do",
    TaskStatus.DOING: "In progress",
    TaskStatus.BLOCKED: "Blocked",
    TaskStatus.DONE: "Done",
}


@dataclass(frozen=True, slots=True)
class Limits:
    """When a card counts as stalled: derived from limits the factory already has, with no new setting."""

    elapsed_s: float
    blocked_s: float | None

    @classmethod
    def of_factory(cls, f: Factory) -> Limits:
        blocked = f.idle_max_hours * 3600 if f.idle_max_hours is not None else None
        return cls(4 * f.turn_timeout_s, blocked)


@dataclass(frozen=True, slots=True)
class Card:
    spec: str
    task: str
    title: str
    status: TaskStatus
    assignee: Agent | None
    system: str | None
    since: datetime | None
    checks_running: str | None
    blocker: str | None
    awaiting_review: bool
    stuck_agent: bool
    stalled_reason: str | None

    @property
    def stalled(self) -> bool:
        return self.stalled_reason is not None

    def as_dict(self) -> dict[str, Any]:
        r = self.assignee
        return {
            "spec": self.spec,
            "task": self.task,
            "title": self.title,
            "status": self.status.value,
            "assignee": (
                {"uuid": r.uuid, "name": r.name, "provider": r.provider.value, "model": r.model} if r else None
            ),
            "system": self.system,
            "since": self.since.isoformat() if self.since else None,
            "checks_running": self.checks_running,
            "blocker": self.blocker,
            "awaiting_review": self.awaiting_review,
            "stuck_agent": self.stuck_agent,
            "stalled": self.stalled,
            "stalled_reason": self.stalled_reason,
        }


@dataclass(frozen=True, slots=True)
class Board:
    generated_at: datetime
    limits: Limits
    specs: tuple[Spec, ...]
    columns: tuple[tuple[TaskStatus, tuple[Card, ...]], ...]

    def cards(self, status: TaskStatus) -> tuple[Card, ...]:
        return next(c for s, c in self.columns if s == status)

    def as_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "limits": {"elapsed_s": self.limits.elapsed_s, "blocked_s": self.limits.blocked_s},
            "specs": [{"id": s.id, "title": s.title, "status": s.status.value} for s in self.specs],
            "columns": [
                {"status": st.value, "label": LABELS[st], "cards": [c.as_dict() for c in cards]}
                for st, cards in self.columns
            ],
        }


@dataclass(frozen=True, slots=True)
class BoardEntry:
    specs: Sequence[Spec]
    tasks: Mapping[str, Sequence[Task]]
    events: Mapping[str, Sequence[dict[str, Any]]]
    """Timeline events per spec, in order."""
    agents: Mapping[str, Agent]
    running_checks: Mapping[tuple[str, str], str]
    stuck_items: frozenset[str]
    limits: Limits
    activity: Mapping[str, datetime] = field(default_factory=dict)
    """Last activity of each agent: the end of its last turn, or now for an agent in the middle of a turn."""


def build_board(entry: BoardEntry, now: datetime) -> Board:
    open_items = tuple(s for s in entry.specs if s.status not in CLOSED_STATES)
    cards = [_card(entry, t, now) for s in open_items for t in entry.tasks.get(s.id, ())]
    columns = tuple((st, tuple(sorted((c for c in cards if c.status == st), key=_column_order))) for st in ORDER)
    return Board(now, entry.limits, open_items, columns)


def _column_order(c: Card) -> tuple[bool, float]:
    """Stalled first; then the longest in the column (no `since` goes last)."""
    return (not c.stalled, c.since.timestamp() if c.since else float("inf"))


def _since(events: Sequence[dict[str, Any]], t: Task) -> datetime | None:
    """When the task entered its current status: the first event of the last run with that status."""
    since: datetime | None = None
    for ev in events:
        if ev.get("kind") != "task" or ev.get("task") != t.id or not ev.get("status"):
            continue
        if ev["status"] != t.status.value:
            since = None
        elif since is None:
            since = datetime.fromisoformat(ev["at"])
    return since


def _last_activity(events: Sequence[dict[str, Any]], t: Task, activity: Mapping[str, datetime]) -> datetime | None:
    """The last time something happened to the task: one of its events (return, checks, review...) or a turn of
    its assignee. An agent working for a long time without reporting does not show up as stalled."""
    ems = [datetime.fromisoformat(ev["at"]) for ev in events if ev.get("task") == t.id]
    if t.assignee and t.assignee in activity:
        ems.append(activity[t.assignee])
    return max(ems, default=None)


def _card(entry: BoardEntry, t: Task, now: datetime) -> Card:
    events = entry.events.get(t.spec, ())
    since = _since(events, t)
    stuck = t.status == TaskStatus.DOING and t.assignee in entry.stuck_items
    checks = entry.running_checks.get((t.spec.upper(), t.id))
    last = now if checks else _last_activity(events, t, entry.activity)
    return Card(
        spec=t.spec,
        task=t.id,
        title=t.title,
        status=t.status,
        assignee=entry.agents.get(t.assignee) if t.assignee else None,
        system=t.system,
        since=since,
        checks_running=checks,
        blocker=t.blocker,
        awaiting_review=t.awaiting_review,
        stuck_agent=stuck,
        stalled_reason=_stalled_reason(t.status, last, now, entry.limits, stuck),
    )


def _stalled_reason(
    status: TaskStatus, last_one: datetime | None, now: datetime, limits: Limits, stuck: bool
) -> str | None:
    if status == TaskStatus.DONE or status == TaskStatus.TODO:
        return None
    if stuck:
        return "agent stuck"
    limit = limits.elapsed_s if status == TaskStatus.DOING else limits.blocked_s
    if last_one is None or limit is None:
        return None
    idle = (now - last_one).total_seconds()
    return f"no activity for {duration(idle)}" if idle > limit else None


def duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h" + (f" {rest} min" if rest else "")
    return f"{hours // 24} d {hours % 24} h"


def _in_order(events: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(events, key=lambda e: datetime.fromisoformat(e["at"]))


def _activity(store: FactoryStore, in_turn: Collection[str], now: datetime) -> dict[str, datetime]:
    return {**last_turn_by_agent(store.runtime), **dict.fromkeys(in_turn, now)}


def task_card(
    store: FactoryStore,
    running_checks: Mapping[tuple[str, str], str],
    t: Task,
    now: datetime,
    in_turn: Collection[str] = (),
) -> Card:
    """The card of one task, open spec or not (the drawer also opens tasks of specs already merged)."""
    entry = BoardEntry(
        specs=(),
        tasks={},
        events={t.spec: _in_order(Timeline(store.runtime).of_spec(t.spec))},
        agents={p.uuid: p for p in store.list_agents()},
        running_checks=running_checks,
        stuck_items=frozenset(SessionStates(store.runtime).stuck_items()),
        limits=Limits.of_factory(store.load_factory()),
        activity=_activity(store, in_turn, now),
    )
    return _card(entry, t, now)


def read_board(
    store: FactoryStore,
    running_checks: Mapping[tuple[str, str], str],
    now: datetime,
    in_turn: Collection[str] = (),
) -> Board:
    """`in_turn`: agents in the middle of a turn right now (only the serve knows); they count as active."""
    specs = store.list_specs()
    open_items = [s for s in specs if s.status not in CLOSED_STATES]
    line = Timeline(store.runtime)
    entry = BoardEntry(
        specs=specs,
        tasks={s.id: store.list_tasks(s.id) for s in open_items},
        events={s.id: _in_order(line.of_spec(s.id)) for s in open_items},
        agents={p.uuid: p for p in store.list_agents()},
        running_checks=running_checks,
        stuck_items=frozenset(SessionStates(store.runtime).stuck_items()),
        limits=Limits.of_factory(store.load_factory()),
        activity=_activity(store, in_turn, now),
    )
    return build_board(entry, now)


def board_text(q: Mapping[str, Any], in_progress_only: bool = False) -> str:
    """The board as text, from its JSON form (`Board.as_dict` or `GET /api/board`): the CLI uses the serve's when
    it is running, and so also shows the checks in progress."""
    if not q["specs"]:
        return "Empty board: no open specs."
    total = sum(len(c["cards"]) for c in q["columns"])
    now = datetime.fromisoformat(q["generated_at"])
    lines = [f"Board · {len(q['specs'])} open specs · {total} tasks"]
    for col in q["columns"]:
        if in_progress_only and col["status"] != TaskStatus.DOING.value:
            continue
        lines.append(f"\n{col['label']} ({len(col['cards'])})")
        lines.extend(f"  {_card_line(c, now)}" for c in col["cards"])
    return "\n".join(lines)


def _card_line(c: Mapping[str, Any], now: datetime) -> str:
    r = c["assignee"]
    who = f"{r['name']} ({r['provider']})" if r else "unassigned"
    parts = [f"{c['spec']}/{c['task']} {c['title']}", who]
    if c["since"]:
        parts.append(f"for {duration((now - datetime.fromisoformat(c['since'])).total_seconds())}")
    if c["system"]:
        parts.append(f"system: {c['system']}")
    if c["checks_running"]:
        parts.append(f"checks running ({c['checks_running']})")
    if c["blocker"]:
        parts.append(f"blocker: {c['blocker']}")
    if c["stalled_reason"]:
        parts.append(f"STALLED: {c['stalled_reason']}")
    return " · ".join(parts)
