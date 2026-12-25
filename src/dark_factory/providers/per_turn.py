"""Base for providers that start one CLI process per turn and continue the conversation by session id
(Cursor, OpenCode). Each subclass says how to build the command line and how to translate a stream line."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from dark_factory.providers.base import (
    AdapterEvent,
    EventQueue,
    SessionSpec,
    read_ndjson,
    start_process,
    stop_process,
)


class PerTurnAdapter(ABC):
    name: str

    def __init__(self, binary: str) -> None:
        self.binary = binary
        self._spec: SessionSpec | None = None
        self._session_id: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._turn: asyncio.Task[None] | None = None
        self._pending: list[str] = []
        self._queue = EventQueue()
        self._stopping = False

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @abstractmethod
    def arguments(self, spec: SessionSpec, message: str) -> list[str]:
        """Command line of one turn; with `self._session_id`, it continues the conversation."""

    @abstractmethod
    def translate_event(self, raw: dict[str, Any]) -> list[AdapterEvent]:
        """One line of the CLI stream as factory events; the turn ends at the `turn_end` event."""

    @abstractmethod
    def prepare(self, spec: SessionSpec) -> None:
        """Files the CLI reads (MCPs, rules, context), written once at the start of the session."""

    def initial_message(self, spec: SessionSpec, message: str) -> str:
        return message

    def process_folder(self, spec: SessionSpec) -> Path:
        return spec.cwd

    def env(self, spec: SessionSpec) -> dict[str, str]:
        return {}

    async def start(self, spec: SessionSpec, first_message: str) -> None:
        self._spec = spec
        self._session_id = spec.resume_id
        self.prepare(spec)
        self._fire(self.initial_message(spec, first_message))

    def _fire(self, message: str) -> None:
        self._turn = asyncio.create_task(self._run_turn(message))

    async def _run_turn(self, message: str) -> None:
        """One turn; any failure becomes `error` and `closed`, so the agent is not left marked as busy."""
        try:
            await self._process_turn(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._pending.clear()
            self._queue.publish(AdapterEvent("error", {"message": f"{type(exc).__name__}: {exc}"}))
            self._queue.publish(AdapterEvent("closed", {"code": None, "unexpected": True}))

    async def _process_turn(self, message: str) -> None:
        assert self._spec is not None
        self._proc = await start_process(
            self._spec,
            *self.arguments(self._spec, message),
            cwd=self.process_folder(self._spec),
            env=self.env(self._spec),
            stdin=asyncio.subprocess.DEVNULL,  # with stdin open, some CLIs wait for input and hang
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert self._proc.stdout is not None
        # stderr is read in parallel: read only at the end, a CLI that writes a lot to it fills the pipe and hangs
        errors = asyncio.create_task(self._proc.stderr.read()) if self._proc.stderr else None
        finished = False
        async for raw in read_ndjson(self._proc.stdout):
            for ev in self.translate_event(raw):
                if ev.data.get("session_id"):
                    self._session_id = ev.data["session_id"]
                finished = finished or ev.kind == "turn_end"
                self._queue.publish(ev)
        code = await self._proc.wait()
        error_output = (await errors) if errors else b""
        if self._stopping:
            return
        if code != 0:
            error = error_output.decode(errors="replace")[-2000:]
            self._queue.publish(AdapterEvent("error", {"code": code, "stderr": error}))
        if not finished:  # the turn process died before the turn ended: the session dropped
            self._pending.clear()
            self._queue.publish(AdapterEvent("closed", {"code": code, "unexpected": True}))
            return
        if self._pending:
            self._fire("\n\n".join(self._pending))
            self._pending.clear()

    async def send(self, message: str) -> None:
        if self._turn and not self._turn.done():
            self._pending.append(message)
        else:
            self._fire(message)

    async def interrupt(self, message: str) -> None:
        self._stopping = True
        await stop_process(self._proc)
        if self._turn:
            await self._turn
        self._stopping = False
        self._fire(message)

    async def stop(self) -> None:
        self._stopping = True
        await stop_process(self._proc)
        if self._turn:
            await self._turn
        self._queue.close()

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._queue.consume()
