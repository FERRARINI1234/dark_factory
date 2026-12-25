from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

from dark_factory.providers.base import AdapterEvent, EventQueue, SessionSpec

Script = Callable[[SessionSpec, str], Awaitable[list[AdapterEvent]]]

_MARKER = "_fake"


def get_stuck() -> AdapterEvent:
    """In a script: the turn never ends (simulates a hung provider)."""
    return AdapterEvent("error", {_MARKER: "get_stuck"})


def crash(code: int = 1) -> AdapterEvent:
    """In a script: the provider process dies without finishing the turn."""
    return AdapterEvent("closed", {_MARKER: "crash", "code": code, "unexpected": True})


class FakeAdapter:
    """Scripted adapter for tests: each message received runs the script, which may call the factory tools
    and returns the turn's events."""

    name = "fake"

    def __init__(self, script: Script) -> None:
        self.script = script
        self._spec: SessionSpec | None = None
        self._queue = EventQueue()
        self._session_id: str | None = None
        self._turns: asyncio.Queue[str] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self.received: list[str] = []
        self.resumed_from: str | None = None

    @property
    def session_id(self) -> str | None:
        return self._session_id

    async def start(self, spec: SessionSpec, first_message: str) -> None:
        self._spec = spec
        self.resumed_from = spec.resume_id
        self._session_id = spec.resume_id or f"fake-{spec.agent_uuid}"
        self._queue.publish(AdapterEvent("session", {"session_id": self._session_id, "model": spec.model}))
        self._worker = asyncio.create_task(self._process())
        await self.send(first_message)

    async def _process(self) -> None:
        assert self._spec is not None
        while True:
            message = await self._turns.get()
            self.received.append(message)
            try:
                events = await self.script(self._spec, message)
            except Exception as exc:
                events = [AdapterEvent("error", {"stderr": repr(exc)})]
            for ev in events:
                marker = ev.data.pop(_MARKER, None)
                if marker == "get_stuck":
                    await asyncio.Event().wait()
                self._queue.publish(ev)
                if marker == "crash":
                    return
            self._queue.publish(AdapterEvent("turn_end", {"result": "ok"}, cost_usd=0.001))

    async def send(self, message: str) -> None:
        await self._turns.put(message)

    async def interrupt(self, message: str) -> None:
        await self.send(message)

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
        self._queue.close()

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._queue.consume()
