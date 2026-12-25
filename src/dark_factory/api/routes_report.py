"""Delivery report by period: specs, pull requests, first review, time and cost."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Response

from dark_factory.admin.report import Period, period_of, read_report, report_csv, report_markdown
from dark_factory.api.deps import orchestrator
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import now

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(orchestrator)]


def _period(since: str | None, until: str | None, tz: str | None) -> Period:
    try:
        return period_of(since, until, now(), _timezone(tz))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _timezone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"unknown time zone: {name!r} (use an IANA name, such as America/New_York)") from None


@router.get("/report")
async def report(
    orch: Orch, since: str | None = None, until: str | None = None, tz: str | None = None
) -> dict[str, Any]:
    """`since`: 7d, 30d, 90d or an ISO date (empty: everything); `until`: an ISO date (empty: now); `tz`: the
    requester's IANA time zone, for dates without a time and for weeks (empty: the machine's)."""
    return await asyncio.to_thread(read_report, orch.store, _period(since, until, tz), now())


@router.get("/report.csv")
async def get_report_csv(
    orch: Orch, since: str | None = None, until: str | None = None, tz: str | None = None
) -> Response:
    d = await asyncio.to_thread(read_report, orch.store, _period(since, until, tz), now())
    # BOM: without it, Excel opens the CSV as latin-1 and garbles accented characters in titles
    return _attachment("\ufeff" + report_csv(d), "text/csv", "report.csv")


@router.get("/report.md")
async def report_md(orch: Orch, since: str | None = None, until: str | None = None, tz: str | None = None) -> Response:
    d = await asyncio.to_thread(read_report, orch.store, _period(since, until, tz), now())
    factory = await asyncio.to_thread(orch.store.load_factory)
    return _attachment(report_markdown(d, factory.name), "text/markdown", "report.md")


def _attachment(text: str, kind: str, name: str) -> Response:
    return Response(
        text, media_type=f"{kind}; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )
