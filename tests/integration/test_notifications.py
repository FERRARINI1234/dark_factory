"""Notifications: each formatter's payload reaches a local HTTP server; a failing destination only logs."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import Destination, Factory
from dark_factory.notify.notifier import Notifier
from dark_factory.orchestrator.events import Event, EventBus
from dark_factory.store.codec import factory_from_meta
from dark_factory.store.factory_store import FactoryStore
from tests.support.server import running_server

TYPES = ("slack", "discord", "teams", "ntfy", "webhook")


class Receiver:
    def __init__(self) -> None:
        self.received_items: dict[str, dict[str, Any]] = {}

    async def receive(self, request: Request) -> Response:
        kind = request.path_params["kind"]
        if kind == "broken":
            return Response(status_code=500)
        body = await request.body()
        self.received_items[kind] = {"params": dict(request.query_params), "body": body.decode()}
        return Response("ok")

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{kind}", self.receive, methods=["POST"])])


def _notifier(
    destinations: tuple[Destination, ...], limit_usd: float | None = None
) -> tuple[Notifier, EventBus, list[float]]:
    events, cost = EventBus(), [0.0]
    factory = Factory(root=Path("/x"), name="Alfa", target_repo="r", notifications=destinations, budget_usd=limit_usd)
    n = Notifier(lambda: factory, events, lambda: cost[0], lambda: {"u1": "Diego"})
    events.listen(n.listen)
    return n, events, cost


async def test_each_formatter_delivers_the_right_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    receiver = Receiver()
    async with running_server(receiver.app()) as root:
        for t in TYPES:
            monkeypatch.setenv(f"DF_TEST_{t.upper()}", f"{root}/{t}")
        n, events, _ = _notifier(tuple(Destination(t, f"DF_TEST_{t.upper()}") for t in TYPES))
        events.publish("spec", spec="SPEC-001", status="pr_open", pr="https://h/pr/7")
        await n.finish_sends()

    r = receiver.received_items
    assert json.loads(r["slack"]["body"]) == {"text": "*[Alfa] PR opened: SPEC-001*\nhttps://h/pr/7"}
    assert json.loads(r["discord"]["body"]) == {"content": "**[Alfa] PR opened: SPEC-001**\nhttps://h/pr/7"}
    card = json.loads(r["teams"]["body"])["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert [b["text"] for b in card["content"]["body"]] == ["[Alfa] PR opened: SPEC-001", "https://h/pr/7"]
    assert r["ntfy"] == {
        "params": {"title": "[Alfa] PR opened: SPEC-001", "tags": "pr_open"},
        "body": "https://h/pr/7",
    }
    webhook = json.loads(r["webhook"]["body"])
    assert webhook["event"] == "pr_open" and webhook["data"] == {"spec": "SPEC-001"}


async def test_failing_destination_only_logs(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    receiver = Receiver()
    async with running_server(receiver.app()) as root:
        monkeypatch.setenv("DF_BROKEN", f"{root}/broken")
        monkeypatch.setenv("DF_GOOD", f"{root}/webhook")
        monkeypatch.delenv("DF_NO_URL", raising=False)
        destinations = (
            Destination("slack", "DF_BROKEN"),
            Destination("slack", "DF_NO_URL"),
            Destination("webhook", "DF_GOOD"),
        )
        n, events, _ = _notifier(destinations)
        with caplog.at_level(logging.WARNING):
            events.publish("spec", spec="SPEC-002", status="merged", pr="p")
            await n.finish_sends()
    assert "webhook" in receiver.received_items
    assert "HTTP 500" in caplog.text and "DF_NO_URL is not set" in caplog.text


def _notices(limit_usd: float | None = None) -> tuple[Any, list[float], EventBus]:
    """`notice(kind, **data)`: the name of the notice the event produces, or None."""
    n, events, cost = _notifier((), limit_usd=limit_usd)

    def notice(kind: str, **data: Any) -> str | None:
        a = n.classify(Event(kind, data))
        return a.event if a else None

    return notice, cost, events


def test_stuck_agent_becomes_a_notice() -> None:
    notice, _, _ = _notices()
    assert notice("agent", agent="u1", status="stuck", reason="no answer") == "stuck_agent"


def test_checks_notify_only_on_the_third_failure_in_a_row() -> None:
    notice, _, _ = _notices()
    checks = {"spec": "S", "task": "T-01", "log": "l"}
    assert [notice("checks", ok=False, **checks) for _ in range(2)] == [None, None]
    assert notice("checks", ok=True, **checks) is None  # a green run resets the count
    assert [notice("checks", ok=False, **checks) for _ in range(3)] == [None, None, "checks_failed_3x"]


def test_budget_notifies_once_at_80_and_once_at_100() -> None:
    notice, cost, _ = _notices(limit_usd=10.0)
    cost[0] = 7.0
    assert notice("agent", agent="u1", cost_usd=0.1) is None
    cost[0] = 8.5
    assert [notice("agent", agent="u1", cost_usd=0.1) for _ in range(2)] == ["budget_80", None]
    cost[0] = 10.0
    assert [notice("agent", agent="u1", cost_usd=0.1) for _ in range(2)] == ["budget_100", None]


def test_only_a_spec_awaiting_the_owner_becomes_a_notice() -> None:
    notice, _, _ = _notices()
    assert notice("spec", spec="S", status="awaiting_owner") == "spec_awaiting_owner"
    assert notice("spec", spec="S", status="in_review") is None


def test_notice_reaches_the_browser_with_the_agent_name() -> None:
    _, _, events = _notices()
    in_browser: list[Event] = []
    events.listen(lambda ev: in_browser.append(ev) if ev.kind == "notification" else None)
    events.publish("agent", agent="u1", status="stuck", reason="x")
    assert in_browser[-1].data["title"] == "Diego is stuck"


def test_invalid_destination_in_factory_md() -> None:
    with pytest.raises(ValueError, match="each destination needs a kind"):
        factory_from_meta(
            Path("/x"), {"name": "a", "target_repo": "r", "notifications": [{"kind": "email", "url_env": "X"}]}
        )


async def test_notify_test_from_the_cli(factory: FactoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    factory.save_factory(
        replace(
            factory.load_factory(), notifications=(Destination("webhook", "DF_CLI"), Destination("slack", "DF_NONE"))
        )
    )
    factory.commit("notifications")
    monkeypatch.delenv("DF_NONE", raising=False)
    receiver = Receiver()
    async with running_server(receiver.app()) as root:
        monkeypatch.setenv("DF_CLI", f"{root}/webhook")
        r = await _invoke(["notify-test", "-f", str(factory.root)])
    assert r.exit_code == 1
    assert "✓ webhook (DF_CLI)" in r.output and "✗ slack (DF_NONE): variable DF_NONE is not set" in r.output
    assert json.loads(receiver.received_items["webhook"]["body"])["event"] == "test"


async def _invoke(args: list[str]) -> Any:
    """The CLI runs asyncio.run: call it in a thread so it does not clash with the test's (and server's) loop."""
    import asyncio

    return await asyncio.to_thread(CliRunner().invoke, app, args)
