"""Notifications: the events that need the owner become a Notice, sent to each destination by webhook and to the
browser.

The `Notifier` listens to the bus. Sends are background tasks with a 5 s timeout: a slow or unreachable destination
only produces a log line, it never holds the orchestrator. The browser gets the same notice as a `notification`
event over SSE.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from dark_factory.domain.models import Destination, Factory
from dark_factory.orchestrator.events import Event, EventBus

log = logging.getLogger(__name__)

EVENTS = (
    "stuck_agent",
    "checks_failed_3x",
    "budget_80",
    "budget_100",
    "spec_budget",
    "spec_awaiting_owner",
    "pr_open",
    "spec_merged",
)
TIMEOUT_S = 5.0
CHECK_FAILURES = 3


@dataclass(frozen=True)
class Notice:
    event: str
    title: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)


def _slack(a: Notice) -> dict[str, Any]:
    return {"json": {"text": f"*{a.title}*\n{a.text}"}}


def _discord(a: Notice) -> dict[str, Any]:
    return {"json": {"content": f"**{a.title}**\n{a.text}"}}


def _teams(a: Notice) -> dict[str, Any]:
    card = {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {"type": "TextBlock", "text": a.title, "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": a.text, "wrap": True},
        ],
    }
    return {
        "json": {
            "type": "message",
            "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}],
        }
    }


def _ntfy(a: Notice) -> dict[str, Any]:
    return {"params": {"title": a.title, "tags": a.event}, "content": a.text.encode("utf-8")}


def _webhook(a: Notice) -> dict[str, Any]:
    return {
        "json": {
            "event": a.event,
            "title": a.title,
            "text": a.text,
            "data": a.data,
            "at": datetime.now().astimezone().isoformat(),
        }
    }


FORMATTERS: dict[str, Callable[[Notice], dict[str, Any]]] = {
    "slack": _slack,
    "discord": _discord,
    "teams": _teams,
    "ntfy": _ntfy,
    "webhook": _webhook,
}


async def send(destination: Destination, notice: Notice, client: httpx.AsyncClient | None = None) -> str | None:
    """Send the notice to the destination. Return None on success, or the reason for the failure."""
    url = os.environ.get(destination.url_env)
    if not url:
        return f"variable {destination.url_env} is not set"
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=TIMEOUT_S) as new_one:
                r = await new_one.post(url, **FORMATTERS[destination.kind](notice))
        else:
            r = await client.post(url, **FORMATTERS[destination.kind](notice))
    except httpx.HTTPError as exc:
        return f"{type(exc).__name__}: {exc}"
    return None if r.is_success else f"HTTP {r.status_code}"


class Notifier:
    def __init__(
        self,
        factory: Callable[[], Factory],
        events: EventBus,
        total_cost: Callable[[], float],
        names: Callable[[], dict[str, str]],
    ) -> None:
        self.factory = factory
        self.events = events
        self.total_cost = total_cost
        self.names = names
        self._check_failures: defaultdict[tuple[str, str], int] = defaultdict(int)
        self._warned_budgets: set[str] = set()
        self._sends: set[asyncio.Task[None]] = set()

    def listen(self, event: Event) -> None:
        notice = self.classify(event)
        if notice is None:
            return
        self.events.publish("notification", event=notice.event, title=notice.title, text=notice.text)
        factory = self.factory()
        notice = Notice(notice.event, f"[{factory.name}] {notice.title}", notice.text, notice.data)
        for destination in factory.notifications:
            if not destination.events or notice.event in destination.events:
                self._schedule(destination, notice)

    def _schedule(self, destination: Destination, notice: Notice) -> None:
        try:
            task = asyncio.get_running_loop().create_task(self._send(destination, notice))
        except RuntimeError:
            return
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)

    async def _send(self, destination: Destination, notice: Notice) -> None:
        if (failure := await send(destination, notice)) is not None:
            log.warning(
                "notification %s to %s (%s) failed: %s", notice.event, destination.kind, destination.url_env, failure
            )

    async def finish_sends(self) -> None:
        """Wait for the sends in progress (for tests and for shutdown)."""
        if self._sends:
            await asyncio.gather(*self._sends, return_exceptions=True)

    def classify(self, ev: Event) -> Notice | None:
        d = ev.data
        if ev.kind == "agent" and d.get("status") == "stuck":
            name = self.names().get(d["agent"], d["agent"])
            return Notice(
                "stuck_agent",
                f"{name} is stuck",
                f"{d.get('reason', '')}. Resume them in the UI or with dark-factory agent resume.",
                {"agent": d["agent"]},
            )
        if ev.kind == "checks" and d.get("task"):
            return self._checks(d)
        if ev.kind == "spec":
            return self._spec(d)
        if ev.kind == "budget" and d.get("reached"):
            return Notice(
                "spec_budget",
                f"{d['spec']} reached its budget",
                f"US$ {d.get('cost_usd', 0):.2f} of US$ {d.get('budget_usd', 0):.2f}. "
                "The spec stopped and is waiting for you.",
                {"spec": d["spec"]},
            )
        if ev.kind == "agent" and d.get("cost_usd") is not None:
            return self._limit()
        return None

    def _checks(self, d: dict[str, Any]) -> Notice | None:
        key = (d["spec"], d["task"])
        if d.get("ok"):
            self._check_failures.pop(key, None)
            return None
        self._check_failures[key] += 1
        if self._check_failures[key] != CHECK_FAILURES:
            return None
        return Notice(
            "checks_failed_3x",
            f"Checks failed {CHECK_FAILURES} times on {d['spec']}/{d['task']}",
            f"Log: {d.get('log', '')}",
            {"spec": d["spec"], "task": d["task"]},
        )

    def _spec(self, d: dict[str, Any]) -> Notice | None:
        status, spec = d.get("status"), d.get("spec")
        if status == "pr_open":
            return Notice("pr_open", f"PR opened: {spec}", str(d.get("pr") or ""), {"spec": spec})
        if status == "merged":
            return Notice("spec_merged", f"{spec} merged", str(d.get("pr") or ""), {"spec": spec})
        if status == "awaiting_owner":
            return Notice(
                "spec_awaiting_owner",
                f"{spec} is waiting for your approval",
                f"Approve or reject it in the UI or with dark-factory approve {spec}.",
                {"spec": spec},
            )
        return None

    def _limit(self) -> Notice | None:
        limit_usd = self.factory().budget_usd
        if not limit_usd:
            return None
        cost = self.total_cost()
        for marker, fraction in (("budget_100", 1.0), ("budget_80", 0.8)):
            if cost >= limit_usd * fraction:
                if marker in self._warned_budgets:
                    return None
                self._warned_budgets.update({"budget_80", marker})
                text = (
                    "The factory paused."
                    if marker == "budget_100"
                    else "The factory pauses when it reaches the budget."
                )
                return Notice(
                    marker,
                    f"Spending at {round(100 * cost / limit_usd)}% of the budget",
                    f"US$ {cost:.2f} of US$ {limit_usd:.2f}. {text}",
                    {"cost_usd": cost, "budget_usd": limit_usd},
                )
        return None
