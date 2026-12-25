"""Delivery report: pure aggregation by period over specs, timeline and traces."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dark_factory.admin.history import HistoryEntry
from dark_factory.admin.report import (
    CSV_COLUMNS,
    Period,
    build_report,
    period_of,
    report_csv,
    report_markdown,
    time_by_stage,
)
from dark_factory.domain.models import PullRequest, Spec, SpecStatus, Task, TaskStatus
from tests.support.team import DIEGO

NOW = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)  # a Thursday


def day(days_ago: float, hours: float = 0) -> datetime:
    return NOW - timedelta(days=days_ago) + timedelta(hours=hours)


def ev(when: datetime, sid: str, kind: str = "spec", **fields: Any) -> dict[str, Any]:
    return {"kind": kind, "at": when.isoformat(), "spec": sid, **fields}


def entry(
    sid: str,
    created: datetime,
    events: list[dict[str, Any]],
    pr_status: str | None = "merged",
    cost: float = 0.0,
) -> HistoryEntry:
    pr = PullRequest(f"https://github.com/o/r/pull/{sid[-1]}", pr_status) if pr_status else PullRequest()
    spec = Spec(sid, f"Spec {sid}", SpecStatus.ARCHIVED, None, None, created, sid.lower(), pr=pr)
    tasks = [Task("T-01", sid, "One", TaskStatus.DONE, assignee=DIEGO)]
    spans = [{"at": created.isoformat(), "spec": sid, "task": "T-01", "cost_usd": cost}] if cost else []
    return HistoryEntry(spec, tasks, sorted(events, key=lambda e: e["at"]), spans, {})


def delivered(sid: str, merge: datetime, hours: float = 6, reviews: tuple[str, ...] = ("approve",)) -> HistoryEntry:
    """A spec created `hours` before the merge: 50% in tasks, then PR opened, reviews and merge."""
    created = merge - timedelta(hours=hours)
    pr_at = created + timedelta(hours=hours / 2)
    events = [
        ev(pr_at, sid, status="pr_open"),
        ev(pr_at + timedelta(minutes=1), sid, status=SpecStatus.IN_REVIEW.value),
    ]
    for i, decision in enumerate(reviews):
        events.append(ev(pr_at + timedelta(minutes=10 + i), sid, "review", decision=decision, reviewer="x"))
    events += [ev(merge, sid, status="merged"), ev(merge, sid, status="archived")]
    return entry(sid, created, events)


def period(days: int | None) -> Period:
    return Period(NOW - timedelta(days=days) if days else None, NOW, "x")


def test_r1_counts_by_merge_date() -> None:
    specs = [delivered("SPEC-001", day(2)), delivered("SPEC-002", day(10)), delivered("SPEC-003", day(20))]
    assert build_report(specs, period(30), NOW)["numbers"]["delivered"] == 3
    r = build_report(specs, period(7), NOW)
    assert r["numbers"]["delivered"] == 1 and [s["id"] for s in r["specs"]] == ["SPEC-001"]
    assert r["numbers"]["prs"] == {"opened": 1, "merged": 1, "closed": 0, "still_open": 0}


def test_opened_specs_count_by_creation() -> None:
    opened = entry("SPEC-004", day(1), [], pr_status=None)
    r = build_report([delivered("SPEC-001", day(20)), opened], period(7), NOW)
    assert r["numbers"]["opened"] == 1 and r["numbers"]["delivered"] == 0


def test_r2_first_review() -> None:
    specs = [
        delivered("SPEC-001", day(1), reviews=("request_changes", "approve")),
        delivered("SPEC-002", day(2), reviews=("approve",)),
    ]
    pr = build_report(specs, period(30), NOW)["numbers"]["first_review"]
    assert pr == {"approved": 1, "reviewed": 2, "fraction": 0.5}
    assert {s["id"]: s["reviews"] for s in build_report(specs, period(30), NOW)["specs"]} == {
        "SPEC-001": 2,
        "SPEC-002": 1,
    }


def test_r3_pr_closed_without_merge_is_not_a_delivery() -> None:
    closed = entry(
        "SPEC-005",
        day(5),
        [ev(day(4), "SPEC-005", status="pr_open"), ev(day(3), "SPEC-005", status="archived")],
        pr_status="closed",
    )
    still = entry("SPEC-006", day(2), [ev(day(1), "SPEC-006", status="pr_open")], pr_status="open")
    n = build_report([closed, still], period(30), NOW)["numbers"]
    assert n["delivered"] == 0
    assert n["prs"] == {"opened": 2, "merged": 0, "closed": 1, "still_open": 1}


def test_r4_stages_with_qa_add_up_to_the_duration() -> None:
    sid, created = "SPEC-007", day(1)
    S = SpecStatus
    milestones = [  # (hours since creation, status)
        (2, S.TASKS_DONE), (2.25, S.IN_QA), (3, S.IN_PROGRESS), (4, S.TASKS_DONE), (4.25, S.IN_QA), (4.75, S.PR_OPEN),
        (4.8, S.IN_REVIEW), (5.5, S.APPROVED), (5.6, S.AWAITING_OWNER), (6, S.MERGED), (6, S.ARCHIVED),
    ]  # fmt: skip
    e = entry(sid, created, [ev(created + timedelta(hours=h), sid, status=s.value) for h, s in milestones])
    times = time_by_stage(e, created + timedelta(hours=6))
    assert times["QA"] == pytest.approx(0.75 * 3600 + 0.5 * 3600)
    assert times["Tasks in progress"] == pytest.approx(3 * 3600)
    assert times["Awaiting the owner"] == pytest.approx(0.4 * 3600)
    assert sum(times.values()) == pytest.approx(6 * 3600)
    r = build_report([e], period(7), NOW)
    assert sum(x["average_s"] for x in r["stages"]) == pytest.approx(r["specs"][0]["duration_s"], abs=5)
    assert r["stages"][0]["name"] == "Tasks in progress"


def test_median_cost_and_weeks() -> None:
    specs = [delivered("SPEC-001", day(1), hours=2), delivered("SPEC-002", day(9), hours=10)]
    specs.append(entry("SPEC-003", day(3, -4), [ev(day(3), "SPEC-003", status="merged")], cost=0.5))
    r = build_report(specs, period(14), NOW)
    n = r["numbers"]
    assert (
        n["median_s"] == 4 * 3600
        and n["cost_usd"] == 0.5
        and n["cost_per_spec_usd"] == pytest.approx(0.5 / 3, abs=1e-6)
    )
    assert [s["start"] for s in r["weeks"]] == ["2026-12-07", "2026-12-14", "2026-12-21"]
    assert [s["merged"] for s in r["weeks"]] == [0, 1, 2]


def test_r6_empty_factory() -> None:
    r = build_report([], period(None), NOW)
    assert r["specs"] == [] and r["weeks"] == [] and r["stages"] == []
    assert r["numbers"]["median_s"] is None and r["numbers"]["first_review"]["fraction"] is None


def test_old_spec_without_merge_event_counts_by_pr_status() -> None:
    old = entry("SPEC-008", day(3), [ev(day(2), "SPEC-008", "task", task="T-01", action="created")])
    assert build_report([old], period(7), NOW)["numbers"]["delivered"] == 1


def test_period_of() -> None:
    assert period_of(None, None, NOW) == Period(None, NOW, "all")
    p = period_of("30d", None, NOW)
    assert p.since == NOW - timedelta(days=30) and p.label == "last 30 days"
    p = period_of("2026-12-01", "2026-12-10", NOW)
    assert p.since is not None and p.since.day == 1 and p.until.day == 10 and p.until.hour == 23
    with pytest.raises(ValueError, match="invalid date"):
        period_of("yesterday", None, NOW)
    with pytest.raises(ValueError, match="starts after it ends"):
        period_of("2026-12-10", "2026-12-01", NOW)


def test_csv_and_markdown() -> None:
    specs = [
        delivered("SPEC-001", day(1), hours=2),
        delivered("SPEC-002", day(2), reviews=("request_changes", "approve")),
    ]
    r = build_report(specs, period(7), NOW)
    lines = report_csv(r).splitlines()
    assert lines[0].split(",") == list(CSV_COLUMNS) and len(lines) == 3
    assert lines[1].startswith("SPEC-001,Spec SPEC-001,") and lines[1].endswith(",https://github.com/o/r/pull/1")
    md = report_markdown(r, "shop")
    assert md.startswith("# Delivery report · shop") and "- Specs delivered: 2" in md
    assert "Approved on first review: 50% (1 of 2)" in md and "[#1](<https://github.com/o/r/pull/1>)" in md
    assert "No specs delivered" in report_markdown(build_report([], period(7), NOW))


def test_weeks_with_events_in_another_time_zone() -> None:
    """A merge recorded in UTC lands in the right week of a period in -03:00 (it used to vanish from the chart)."""
    minus_3 = timezone(timedelta(hours=-3))
    now = NOW.astimezone(minus_3)
    e = delivered("SPEC-001", datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    r = build_report([e], Period(now - timedelta(days=14), now, "x"), now)
    assert {s["start"]: s["merged"] for s in r["weeks"]}["2026-12-14"] == 1


def test_closed_pr_of_a_reopened_spec_does_not_count_as_closed_now() -> None:
    reopened = entry("SPEC-005", day(40), [ev(day(39), "SPEC-005", status="pr_open")], pr_status="closed")
    reopened = replace(reopened, spec=replace(reopened.spec, status=SpecStatus.IN_PROGRESS))
    assert build_report([reopened], period(7), NOW)["numbers"]["prs"]["closed"] == 0


def test_spec_with_broken_data_is_left_out_alone() -> None:
    good = delivered("SPEC-001", day(1))
    broken = delivered("SPEC-002", day(2))
    broken = replace(broken, events=[*broken.events, {"kind": "spec", "at": "yesterday", "status": "x"}])
    r = build_report([good, broken], period(7), NOW)
    assert [s["id"] for s in r["specs"]] == ["SPEC-001"] and r["ignored"] == ["SPEC-002"]


def test_titles_do_not_become_formulas_or_active_markdown() -> None:
    e = delivered("SPEC-001", day(1))
    e = replace(e, spec=replace(e.spec, title='=HYPERLINK("http://x") ![p](http://t/p.png) a|b'))
    r = build_report([e], period(7), NOW)
    assert report_csv(r).splitlines()[1].split(",", 2)[1].startswith("\"'=HYPERLINK")
    md = report_markdown(r)
    assert "![p](" not in md and "\\!\\[p\\]" in md and "a\\|b" in md


def test_period_bounds() -> None:
    p = period_of("2026-12-01", "2026-12-10", NOW)
    assert p.contains(p.until.replace(microsecond=999999)) and p.label == ""
    assert period_of("1d", None, NOW).label == "last day"
    assert period_of("24h", None, NOW).label == "last 24 hours"
    with pytest.raises(ValueError, match="too long"):
        period_of("999999999d", None, NOW)


def test_compares_with_the_previous_period_of_the_same_length() -> None:
    specs = [delivered("SPEC-001", day(2)), delivered("SPEC-002", day(9)), delivered("SPEC-003", day(12))]
    r = build_report(specs, period(7), NOW)
    a = r["previous"]
    assert datetime.fromisoformat(a["since"]) == NOW - timedelta(days=14)
    assert datetime.fromisoformat(a["until"]) < NOW - timedelta(days=7)
    assert (r["numbers"]["delivered"], a["numbers"]["delivered"]) == (1, 2)
    assert "Previous period (2026-12-10 to 2026-12-17): 2 spec(s) delivered" in report_markdown(r)


def test_all_has_no_previous_period() -> None:
    r = build_report([delivered("SPEC-001", day(2))], period(None), NOW)
    assert r["previous"] is None and "Previous period" not in report_markdown(r)


def test_merge_on_the_boundary_counts_only_in_the_current_period() -> None:
    start = NOW - timedelta(days=7)
    r = build_report([delivered("SPEC-001", start)], period(7), NOW)
    assert (r["numbers"]["delivered"], r["previous"]["numbers"]["delivered"]) == (1, 0)


# ---------- PR cycles ----------

PR_A, PR_B = "https://github.com/o/r/pull/1", "https://github.com/o/r/pull/2"


def _prs(events: list[dict[str, Any]]) -> Any:
    e = entry("SPEC-001", day(20), events, pr_status="merged")
    return build_report([e], period(30), NOW)["numbers"]["prs"]


def test_back_to_review_with_the_same_pr_is_not_a_new_opening() -> None:
    events = [
        ev(day(10), "SPEC-001", status="pr_open", pr=PR_A),
        ev(day(9), "SPEC-001", status="changes_requested", pr=PR_A),
        ev(day(8), "SPEC-001", status="pr_open", pr=PR_A),
        ev(day(7), "SPEC-001", status="merged", pr=PR_A),
        ev(day(7), "SPEC-001", status="archived", pr=PR_A),
    ]
    assert (_prs(events)["opened"], _prs(events)["closed"]) == (1, 0)


def test_closed_and_reopened_pr_counts_two_openings_and_one_closing() -> None:
    events = [
        ev(day(10), "SPEC-001", status="pr_open", pr=PR_A),
        ev(day(9), "SPEC-001", status="archived", pr=PR_A),
        ev(day(8), "SPEC-001", status="pr_open", pr=PR_A),
        ev(day(7), "SPEC-001", status="merged", pr=PR_A),
    ]
    assert (_prs(events)["opened"], _prs(events)["closed"]) == (2, 1)


def test_pr_replaced_by_another_counts_both_openings() -> None:
    events = [
        ev(day(10), "SPEC-001", status="pr_open", pr=PR_A),
        ev(day(8), "SPEC-001", status="pr_open", pr=PR_B),
        ev(day(7), "SPEC-001", status="merged", pr=PR_B),
    ]
    assert _prs(events)["opened"] == 2


# ---------- requester time zone ----------


def test_date_without_time_uses_the_requester_time_zone() -> None:
    sp = ZoneInfo("America/Sao_Paulo")
    p = period_of("2026-12-01", "2026-12-10", NOW, sp)
    assert p.since == datetime(2026, 12, 1, tzinfo=sp) and p.since.astimezone(UTC).hour == 3
    assert p.until == datetime(2026, 12, 10, 23, 59, 59, 999999, tzinfo=sp)


def test_weeks_in_the_requester_time_zone() -> None:
    # Sunday 12/27 at 01:00 UTC is still Saturday 12/26 in São Paulo: it stays in the week of 12/21
    merge = datetime(2026, 12, 27, 1, 0, tzinfo=UTC)
    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    p = period_of("30d", None, now, ZoneInfo("America/Sao_Paulo"))
    weeks = build_report([delivered("SPEC-001", merge)], p, now)["weeks"]
    assert [s["start"] for s in weeks if s["merged"]] == ["2026-12-21"]
