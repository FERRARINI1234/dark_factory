"""Delivery report: how much the factory delivered in a period — specs, pull requests, first review, time (and
where it goes) and cost, with the list of delivered specs.

`build_report` is pure; `read_report` reads the factory files (each timeline once, the traces only once) and calls
it. Each spec's numbers come from `build_history`: the report table and the History page show the same number.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from dark_factory.admin.history import HistoryEntry, pr_number, spec_end, spec_entry, spec_numbers
from dark_factory.domain.models import SpecStatus as S
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.metrics import interval
from dark_factory.telemetry.timeline import spans_by_spec

STAGES: tuple[tuple[str, frozenset[str]], ...] = (
    ("Tasks in progress", frozenset({S.DRAFT.value, S.IN_PROGRESS.value, S.STUCK.value})),
    ("Sync and PR", frozenset({S.TASKS_DONE.value, S.APPROVED.value})),
    ("QA", frozenset({S.IN_QA.value})),
    ("PR review", frozenset({S.PR_OPEN.value, S.IN_REVIEW.value, S.CHANGES_REQUESTED.value})),
    ("Awaiting the owner", frozenset({S.AWAITING_OWNER.value, S.AWAITING_POLICY.value})),
)
"""Each spec status counts toward one stage. Statuses not listed (merged, archived) do not count: they come after
the merge."""
STAGE_BY_STATUS = {status: name for name, everyone in STAGES for status in everyone}
UNITS = {
    "d": ("last day", "last {} days"),
    "h": ("last hour", "last {} hours"),
    "m": ("last minute", "last {} minutes"),
}
log = logging.getLogger(__name__)
MAX_WEEKS = 26
ALL = "all"
CSV_COLUMNS = (
    "spec", "title", "delivered_at", "tasks", "commits", "returns", "pr_reviews", "request_to_merge_h",
    "cost_usd", "pr",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Period:
    since: datetime | None
    """None: since the beginning."""
    until: datetime
    label: str

    def contains(self, when: datetime | None) -> bool:
        return when is not None and (self.since is None or when >= self.since) and when <= self.until


def period_of(since: str | None, until: str | None, now: datetime, tz: tzinfo | None = None) -> Period:
    """`since`: 7d, 30d, 90d (as in Metrics), an ISO date, or empty (or "all") for everything. `until`: an ISO date,
    or now. `tz`: the requester's time zone (the UI sends the browser's); it applies to dates without a time and to
    weeks. Without it, the machine's. `ValueError` with an explanation if any of them makes no sense."""
    now = now.astimezone(tz)
    end = _data(until, end_of_day=True, tz=tz) if until else now
    if not since or since.lower() == ALL:
        return Period(None, end, ALL)
    number, unit = since[:-1], since[-1:].lower()
    if unit in UNITS and number.isdigit():
        try:
            start = interval(since, end)
        except OverflowError:
            raise ValueError(f"period too long: {since!r}") from None
        assert start is not None
        one, several = UNITS[unit]
        return Period(start, end, one if int(number) == 1 else several.format(int(number)))
    start = _data(since, end_of_day=False, tz=tz)
    if start > end:
        raise ValueError("the period starts after it ends")
    return Period(start, end, "")


def _data(text: str, end_of_day: bool, tz: tzinfo | None = None) -> datetime:
    try:
        d = datetime.fromisoformat(text)
        if len(text) <= 10 and end_of_day:
            d = d.replace(hour=23, minute=59, second=59, microsecond=999999)
        if d.tzinfo:
            return d
        return d.replace(tzinfo=tz) if tz else d.astimezone()
    except (ValueError, OverflowError):
        raise ValueError(f"invalid date: {text!r} (use YYYY-MM-DD)") from None


def read_report(store: FactoryStore, period: Period, now: datetime) -> dict[str, Any]:
    spans = spans_by_spec(store.runtime)
    names = {p.uuid: p.name for p in store.list_agents()}
    entries = [spec_entry(store, s, spans.get(s.id.upper(), []), names) for s in store.list_specs()]
    return build_report(entries, period, now)


# ---------- aggregation ----------


@dataclass(frozen=True, slots=True)
class _Milestones:
    """When each thing happened in a spec, from the timeline's `spec` events."""

    delivered_at: datetime | None
    prs_opened_at: tuple[datetime, ...]
    """Each PR opening: the first one, a new PR (another URL) or the same one reopened after being closed."""
    prs_closed_at: tuple[datetime, ...]
    """Each PR closed without a merge."""


def build_report(entries: Sequence[HistoryEntry], period: Period, now: datetime) -> dict[str, Any]:
    """The report for the period and, if it has a start, the numbers of the previous period of the same length."""
    d = _build(entries, period, now)
    previous = previous_period(period)
    d["previous"] = (
        None
        if previous is None
        else {
            "since": previous.since.isoformat() if previous.since else None,
            "until": previous.until.isoformat(),
            "numbers": _build(entries, previous, now)["numbers"],
        }
    )
    return d


def previous_period(period: Period) -> Period | None:
    """The period of the same length that ends right before this one starts. "All" has no previous period."""
    if period.since is None:
        return None
    return Period(period.since - (period.until - period.since), period.since - timedelta(microseconds=1), "")


def _build(entries: Sequence[HistoryEntry], period: Period, now: datetime) -> dict[str, Any]:
    delivered_specs: list[tuple[HistoryEntry, datetime]] = []
    times: list[dict[str, float]] = []
    opened: list[datetime] = []
    closed = 0
    ignored: list[str] = []
    lines = []
    for e in entries:
        try:  # a broken event or SPEC.md takes only this spec out of the report
            m = _milestones(e, now)
            line, elapsed = None, None
            if m.delivered_at is not None and period.contains(m.delivered_at):
                line, elapsed = _line(e, spec_numbers(e, now), m.delivered_at), time_by_stage(e, m.delivered_at)
        except (KeyError, TypeError, ValueError):
            log.warning("report: skipped %s", e.spec.id, exc_info=True)
            ignored.append(e.spec.id)
            continue
        opened += [when for when in m.prs_opened_at if period.contains(when)]
        closed += sum(period.contains(when) for when in m.prs_closed_at)
        if line is not None and elapsed is not None and m.delivered_at is not None:
            delivered_specs.append((e, m.delivered_at))
            lines.append(line)
            times.append(elapsed)
    lines.sort(key=lambda x: x["delivered_at"], reverse=True)
    by_spec = [e for e, _ in delivered_specs]
    return {
        "period": {
            "since": period.since.isoformat() if period.since else None,
            "until": period.until.isoformat(),
            "label": period.label,
        },
        "generated_at": now.isoformat(),
        "numbers": _numbers(entries, lines, period, len(opened), closed, by_spec),
        **_weeks(opened, [when for _, when in delivered_specs], period),
        "stages": _stages(times),
        "specs": lines,
        "ignored": ignored,
    }


def _milestones(e: HistoryEntry, now: datetime) -> _Milestones:
    def first_one(status: str) -> datetime | None:
        ev = next((ev for ev in e.events if ev["kind"] == "spec" and ev.get("status") == status), None)
        return datetime.fromisoformat(ev["at"]) if ev else None

    closed, end = spec_end(e, now)
    last_one = end if closed else None  # old spec without the event: its last event, only if it has finished
    delivered = first_one("merged") or (last_one if e.spec.pr.status == "merged" else None)
    openings, closings = _pr_cycles(e.events)
    if not closings and e.spec.pr.status == "closed" and last_one is not None:
        closings = [last_one]  # old spec without the archive event
    return _Milestones(delivered, tuple(openings), tuple(closings))


def _pr_cycles(events: Sequence[dict[str, Any]]) -> tuple[list[datetime], list[datetime]]:
    """PR openings and closings without a merge, from the `spec` events. Going back to `pr_open` after changes were
    requested, with the same PR still open, is not a new opening; archiving without a merge is closing without one."""
    openings: list[datetime] = []
    closings: list[datetime] = []
    open_pr: str | None = None  # URL of the PR open right now ("" if the event has no URL)
    merged = False
    for ev in events:
        if ev["kind"] != "spec":
            continue
        status, at = ev.get("status"), datetime.fromisoformat(ev["at"])
        if status == "pr_open" and (open_pr is None or (ev.get("pr") or "") != open_pr):
            openings.append(at)
            open_pr, merged = ev.get("pr") or "", False
        elif status == "merged":
            merged = True
        elif status == "archived" and open_pr is not None:
            if not merged:
                closings.append(at)
            open_pr = None
    return openings, closings


def _line(e: HistoryEntry, n: dict[str, Any], delivered_at: datetime) -> dict[str, Any]:
    return {
        "id": e.spec.id,
        "title": e.spec.title,
        "delivered_at": delivered_at.isoformat(),
        "tasks": n["tasks"]["work"],
        "commits": n["commits"]["current"],
        "returns": n["returns"]["total"],
        "reviews": n["reviews"]["total"],
        "duration_s": round(n["duration_s"]),
        "cost_usd": n["cost"]["total_usd"],
        "pr": {"url": e.spec.pr.url, "number": pr_number(e.spec.pr.url)},
    }


def _numbers(
    entries: Sequence[HistoryEntry],
    lines: Sequence[dict[str, Any]],
    period: Period,
    opened: int,
    closed: int,
    by_spec: Sequence[HistoryEntry],
) -> dict[str, Any]:
    reviewed = [r for r in (_first_review(e) for e in by_spec) if r is not None]
    approved = sum(1 for r in reviewed if r == "approve")
    cost = round(sum(x["cost_usd"] for x in lines), 6)
    return {
        "delivered": len(lines),
        "opened": sum(1 for e in entries if period.contains(e.spec.created_at)),
        "prs": {
            "opened": opened,
            "merged": len(lines),
            "closed": closed,
            "still_open": sum(1 for e in entries if e.spec.pr.status == "open"),
        },
        "first_review": {
            "approved": approved,
            "reviewed": len(reviewed),
            "fraction": round(approved / len(reviewed), 4) if reviewed else None,
        },
        "median_s": round(statistics.median(x["duration_s"] for x in lines)) if lines else None,
        "cost_usd": cost,
        "cost_per_spec_usd": round(cost / len(lines), 6) if lines else None,
    }


def _first_review(e: HistoryEntry) -> str | None:
    return next((str(ev.get("decision")) for ev in e.events if ev["kind"] == "review"), None)


def _weeks(opened: Sequence[datetime], merged: Sequence[datetime], period: Period) -> dict[str, Any]:
    """PRs opened and merged per week (Monday to Sunday), up to the last `MAX_WEEKS`. Dates move to the time zone of
    the period's end before becoming a week: events recorded in another time zone land in the right week."""
    tz = period.until.tzinfo

    def week(d: datetime) -> date:
        day = d.astimezone(tz).date()
        return day - timedelta(days=day.weekday())

    dates = [*opened, *merged]
    if period.since is None and not dates:
        return {"weeks": [], "weeks_omitted": 0}
    start, end = week(period.since or min(dates)), week(period.until)
    all_weeks = [start + timedelta(days=7 * i) for i in range((end - start).days // 7 + 1)]
    by_opened, by_merged = Counter(map(week, opened)), Counter(map(week, merged))
    return {
        "weeks": [
            {"start": s.isoformat(), "opened": by_opened[s], "merged": by_merged[s]} for s in all_weeks[-MAX_WEEKS:]
        ],
        "weeks_omitted": max(0, len(all_weeks) - MAX_WEEKS),
    }


def _stages(times: Sequence[dict[str, float]]) -> list[dict[str, Any]]:
    """Average time per delivered spec in each stage. The request → merge interval is sliced by the `spec` events:
    the time between one status and the next goes to that status's stage; the sum is the spec's duration."""
    if not times:
        return []
    by_stage = dict.fromkeys((name for name, _ in STAGES), 0.0)
    for elapsed in times:
        for name, seconds in elapsed.items():
            by_stage[name] += seconds
    total = sum(by_stage.values())
    averages = [
        {"name": name, "average_s": round(s / len(times)), "fraction": round(s / total, 4) if total else 0.0}
        for name, s in by_stage.items()
    ]
    return sorted(averages, key=lambda x: x["average_s"], reverse=True)


def time_by_stage(e: HistoryEntry, end: datetime) -> dict[str, float]:
    """Seconds in each stage, from the spec's creation to `end`. Before its first event, the spec is in tasks.
    Time in a status outside `STAGES` (e.g. archived and then reopened) does not count."""
    stage_of = STAGE_BY_STATUS
    times = dict.fromkeys((name for name, _ in STAGES), 0.0)
    status, since = S.IN_PROGRESS.value, e.spec.created_at
    for ev in e.events:
        if ev["kind"] != "spec":
            continue
        when = min(datetime.fromisoformat(ev["at"]), end)
        if status in stage_of and when > since:
            times[stage_of[status]] += (when - since).total_seconds()
        status, since = str(ev.get("status")), max(when, since)
    if status in stage_of and end > since:
        times[stage_of[status]] += (end - since).total_seconds()
    return times


# ---------- export ----------


def report_csv(d: dict[str, Any]) -> str:
    """One row per delivered spec, with the columns of the on-screen table."""
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for s in d["specs"]:
        writer.writerow(
            [
                _cell(s["id"]),
                _cell(s["title"]),
                s["delivered_at"],
                s["tasks"],
                s["commits"],
                s["returns"],
                s["reviews"],
                round(s["duration_s"] / 3600, 2),
                f"{s['cost_usd']:.4f}",
                s["pr"]["url"] or "",
            ]
        )
    return output.getvalue()


def _cell(text: str) -> str:
    """Spreadsheets run a cell starting with = + - @ as a formula: a leading apostrophe keeps it as text."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _safe_markdown(text: str) -> str:
    """A title on a single line, with no active markup (link, image, emphasis, table cell)."""
    return re.sub(r"([\\`*_\[\]()<>!|#~])", r"\\\1", " ".join(text.split()))


def report_markdown(d: dict[str, Any], factory: str = "") -> str:
    """The whole report in Markdown: period, numbers, where the time goes and the table of delivered specs."""
    n, prs, rev = d["numbers"], d["numbers"]["prs"], d["numbers"]["first_review"]
    title = f"# Delivery report{f' · {factory}' if factory else ''}"
    lines = [title, "", f"Period: {_period_label(d)}.", ""]
    if not d["specs"]:
        lines.append("No specs delivered in the period.")
    first = f"{round(rev['fraction'] * 100)}% ({rev['approved']} of {rev['reviewed']})" if rev["reviewed"] else "—"
    lines += [
        "## Numbers",
        "",
        f"- Specs delivered: {n['delivered']} (opened in the period: {n['opened']})",
        f"- PRs: {prs['opened']} opened, {prs['merged']} merged, {prs['closed']} closed without merge"
        f" ({prs['still_open']} still open)",
        f"- Approved on first review: {first}",
        f"- Request → merge (median): {duration(n['median_s']) if n['median_s'] is not None else '—'}",
        f"- Cost of delivered specs: {_usd(n['cost_usd'])}"
        + (f" ({_usd(n['cost_per_spec_usd'])} per spec)" if n["cost_per_spec_usd"] is not None else ""),
    ]
    if d.get("previous"):
        lines += ["", _previous_line(d["previous"])]
    if d["stages"]:
        lines += ["", "## Where spec time goes", "", "Average per delivered spec, from request to merge.", ""]
        lines += [f"- {e['name']}: {duration(e['average_s'])} ({round(e['fraction'] * 100)}%)" for e in d["stages"]]
    if d["specs"]:
        lines += [
            "",
            "## Delivered specs",
            "",
            "| Spec | Tasks | Commits | Returns | PR reviews | Request → merge | Cost | PR |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for s in d["specs"]:
            pr = _pr_as_markdown(s["pr"])
            safe_title = _safe_markdown(s["title"])
            lines.append(
                f"| {s['id']} {safe_title} | {s['tasks']} | {s['commits']} | {s['returns']} | {s['reviews']}"
                f" | {duration(s['duration_s'])} | {_usd(s['cost_usd'])} | {pr} |"
            )
    return "\n".join(lines) + "\n"


def _usd(value: float) -> str:
    return f"US$ {value:.2f}"


def _pr_as_markdown(pr: dict[str, Any]) -> str:
    """A link only for an http(s) URL; a PR on the local host (local://) stays as text."""
    label = f"#{pr['number']}" if pr["number"] else "PR"
    url = pr["url"] or ""
    if url.startswith(("http://", "https://")) and not re.search(r"[\s()<>]", url):
        return f"[{label}](<{url}>)"
    return label if pr["number"] else "—"


def _previous_line(a: dict[str, Any]) -> str:
    n, rev = a["numbers"], a["numbers"]["first_review"]
    dates = f"{datetime.fromisoformat(a['since']):%Y-%m-%d} to {datetime.fromisoformat(a['until']):%Y-%m-%d}"
    parts = [
        f"{n['delivered']} spec(s) delivered",
        f"{n['prs']['opened']} PR(s) opened",
        f"{n['prs']['merged']} merged",
        f"first review {round(rev['fraction'] * 100)}%" if rev["reviewed"] else "no reviews",
        f"median {duration(n['median_s'])}" if n["median_s"] is not None else "no median",
        f"cost {_usd(n['cost_usd'])}",
    ]
    return f"Previous period ({dates}): " + ", ".join(parts) + "."


def _period_label(d: dict[str, Any]) -> str:
    p = d["period"]
    until = datetime.fromisoformat(p["until"])
    if p["since"] is None:
        return f"all, until {until:%Y-%m-%d}"
    dates = f"{datetime.fromisoformat(p['since']):%Y-%m-%d} to {until:%Y-%m-%d}"
    return f"{p['label']} ({dates})" if p["label"] else dates


def duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    hours = minutes // 60
    if hours >= 24:
        return f"{hours // 24} d {hours % 24} h"
    return f"{hours} h {minutes % 60:02d}" if hours else f"{minutes} min"
