"""Read-only dashboard of several factories: what each one is doing, what awaits the owner and how much it spent.

Specs come from each factory's files (the source of truth, running or not); situation, stuck agents and live
spending come from the serve's API, when it is running.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from importlib import resources
from typing import Any

import httpx

from dark_factory.admin.routing import registered
from dark_factory.domain.models import SpecStatus
from dark_factory.orchestrator.processes import ServeRecord
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.index import Telemetry

CLOSED = (SpecStatus.MERGED, SpecStatus.ARCHIVED)
DEADLINE_S = 2.0
RUNNING, PAUSED, STOPPED, NO_RESPONSE = "running", "paused", "stopped", "no response"


@dataclass
class FactorySummary:
    name: str
    root: str
    situation: str  # running | paused | stopped | no response
    open_specs: int = 0
    awaiting_owner: list[str] = field(default_factory=list)
    budget_blocked: list[str] = field(default_factory=list)
    stuck: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    budget_usd: float | None = None
    url: str | None = None
    reason: str | None = None


def summarize(store: FactoryStore, client: httpx.Client) -> FactorySummary:
    f = store.load_factory()
    open_items = [s for s in store.list_specs() if s.status not in CLOSED]
    summary = FactorySummary(
        name=f.name,
        root=str(store.root),
        situation=STOPPED,
        open_specs=len(open_items),
        awaiting_owner=[s.id for s in open_items if s.status is SpecStatus.AWAITING_OWNER],
        budget_blocked=[s.id for s in open_items if s.budget_blocked],
        budget_usd=f.budget_usd,
    )
    active = ServeRecord(store.runtime).active()
    if active is None:
        summary.cost_usd = round(Telemetry.load(store.runtime).total_cost, 4)
        return summary
    summary.url = f"http://127.0.0.1:{active.port}"
    try:
        factory = client.get(f"{summary.url}/api/factory").json()
        agents = client.get(f"{summary.url}/api/agents").json()
    except (httpx.HTTPError, ValueError):
        summary.situation = NO_RESPONSE
        summary.cost_usd = round(Telemetry.load(store.runtime).total_cost, 4)
        return summary
    summary.situation = PAUSED if factory.get("paused") else RUNNING
    summary.reason = factory.get("reason")
    summary.cost_usd = float(factory.get("total_cost_usd") or 0.0)
    summary.budget_usd = factory.get("budget_usd")
    summary.stuck = [p["name"] for p in agents if (p.get("state") or {}).get("status") == "stuck"]
    return summary


def set_summary(stores: list[FactoryStore] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=DEADLINE_S) as client:
        factories = [summarize(s, client) for s in (stores if stores is not None else registered())]
    return {
        "factories": [asdict(r) for r in factories],
        "total": {
            "cost_usd": round(sum(r.cost_usd for r in factories), 4),
            "open_specs": sum(r.open_specs for r in factories),
            "awaiting_owner": sum(len(r.awaiting_owner) for r in factories),
            "stuck": sum(len(r.stuck) for r in factories),
            "running": sum(r.situation in (RUNNING, PAUSED) for r in factories),
        },
    }


def table(data: dict[str, Any]) -> str:
    """The summary as text, for `status --factories` and `/df-status` without a factory."""
    lines = []
    for r in data["factories"]:
        notices = [
            f"awaiting owner: {', '.join(r['awaiting_owner'])}" if r["awaiting_owner"] else "",
            f"stuck: {', '.join(r['stuck'])}" if r["stuck"] else "",
            f"over budget: {', '.join(r['budget_blocked'])}" if r["budget_blocked"] else "",
        ]
        limit_usd = f" of US$ {r['budget_usd']:g}" if r["budget_usd"] else ""
        extra = " · ".join(a for a in notices if a)
        lines.append(
            f"- {r['name']} · {r['situation']} · {r['open_specs']} open specs · US$ {r['cost_usd']:.2f}{limit_usd}"
            + (f" · {extra}" if extra else "")
            + (f" · {r['url']}" if r["url"] else "")
        )
    t = data["total"]
    lines.append(
        f"Total: {len(data['factories'])} factories ({t['running']} running) · {t['open_specs']} open specs · "
        f"{t['awaiting_owner']} awaiting the owner · {t['stuck']} stuck · US$ {t['cost_usd']:.2f}"
    )
    return "\n".join(lines)


def page() -> str:
    return resources.files("dark_factory.admin").joinpath("dashboard.html").read_text(encoding="utf-8")


def create_dashboard_app() -> Any:
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    app = FastAPI(title="dark_factory · dashboard")

    @app.get("/", response_class=HTMLResponse)
    def start() -> str:
        return page()

    @app.get("/api/dashboard")
    def dashboard() -> dict[str, Any]:
        return set_summary()

    return app
