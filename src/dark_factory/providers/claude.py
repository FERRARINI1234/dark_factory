from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from dark_factory.providers.base import (
    AdapterEvent,
    EventQueue,
    SessionSpec,
    read_ndjson,
    start_process,
    stop_process,
)
from dark_factory.providers.isolation import Boundary, IsolationLevel


def translate(event: dict[str, Any], accumulated_cost: float) -> tuple[list[AdapterEvent], float]:
    """Converts a Claude Code stream-json event into normalized events.
    The result's `total_cost_usd` accumulates over the process; we return the turn's delta."""
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        return [
            AdapterEvent("session", {"session_id": event.get("session_id"), "model": event.get("model")})
        ], accumulated_cost
    if kind == "assistant":
        msg = event.get("message") or {}
        output: list[AdapterEvent] = []
        for block in msg.get("content") or []:
            if block.get("type") == "text" and block.get("text"):
                output.append(AdapterEvent("text", {"text": block["text"]}))
            elif block.get("type") == "tool_use":
                output.append(AdapterEvent("tool", {"name": block.get("name"), "input": block.get("input")}))
        usage = msg.get("usage") or {}
        if usage:
            cache = int(usage.get("cache_read_input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0))
            tokens_in = int(usage.get("input_tokens", 0))
            output.append(
                AdapterEvent(
                    "usage",
                    tokens_in=tokens_in,
                    tokens_out=int(usage.get("output_tokens", 0)),
                    tokens_cache=cache,
                    context=tokens_in + cache,
                )
            )
        return output, accumulated_cost
    if kind == "result":
        total = float(event.get("total_cost_usd") or 0.0)
        delta = max(total - accumulated_cost, 0.0)
        data = {
            "result": event.get("result"),
            "error": bool(event.get("is_error")),
            "session_id": event.get("session_id"),
        }
        return [AdapterEvent("turn_end", data, cost_usd=delta)], max(total, accumulated_cost)
    return [], accumulated_cost


class ClaudeAdapter:
    """A live `claude -p` process that receives messages on stdin as stream-json."""

    name = "claude"

    def __init__(self, binary: str = "claude") -> None:
        self.binary = binary
        self._proc: asyncio.subprocess.Process | None = None
        self._spec: SessionSpec | None = None
        self._session_id: str | None = None
        self._queue = EventQueue()
        self._reader: asyncio.Task[None] | None = None
        self._stopping = False

    @property
    def session_id(self) -> str | None:
        return self._session_id

    def arguments(self, spec: SessionSpec, mcp_config: str) -> list[str]:
        args = [
            self.binary,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            spec.model,
            "--append-system-prompt-file",
            str(spec.context_md),
            "--mcp-config",
            mcp_config,
            "--strict-mcp-config",
            "--permission-mode",
            "bypassPermissions",
        ]
        settings = (spec.boundary or Boundary(IsolationLevel.NONE, spec.cwd, spec.dir_runtime, ())).settings_claude(
            spec.deny_commands
        )
        if settings != {"permissions": {"deny": []}}:
            args += ["--settings", json.dumps(settings)]
        if spec.resume_id:
            args += ["--resume", spec.resume_id]
        else:
            self._session_id = str(uuid.uuid4())
            args += ["--session-id", self._session_id]
        return args

    def _write_mcp(self, spec: SessionSpec) -> str:
        spec.dir_runtime.mkdir(parents=True, exist_ok=True)
        path = spec.dir_runtime / "mcp.json"
        path.write_text(json.dumps({"mcpServers": spec.mcp_servers}, indent=2), encoding="utf-8")
        path.chmod(0o600)
        return str(path)

    async def start(self, spec: SessionSpec, first_message: str) -> None:
        self._spec = spec
        if spec.resume_id:
            self._session_id = spec.resume_id
        self._proc = await start_process(
            spec,
            *self.arguments(spec, self._write_mcp(spec)),
            cwd=spec.cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._reader = asyncio.create_task(self._read(self._proc))
        await self.send(first_message)

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        cost = 0.0
        async for raw in read_ndjson(proc.stdout):
            events, cost = translate(raw, cost)
            for ev in events:
                if ev.kind == "session" and ev.data.get("session_id"):
                    self._session_id = ev.data["session_id"]
                self._queue.publish(ev)
        code = await proc.wait()
        if not self._stopping and code != 0:
            error = (await proc.stderr.read()).decode(errors="replace")[-2000:] if proc.stderr else ""
            self._queue.publish(AdapterEvent("error", {"code": code, "stderr": error}))
        if not self._stopping:
            self._queue.publish(AdapterEvent("closed", {"code": code, "unexpected": True}))

    async def send(self, message: str) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.returncode is not None:
            raise RuntimeError("Claude session is not active")
        line = json.dumps({"type": "user", "message": {"role": "user", "content": message}}, ensure_ascii=False)
        self._proc.stdin.write((line + "\n").encode())
        await self._proc.stdin.drain()

    async def interrupt(self, message: str) -> None:
        assert self._spec is not None
        self._stopping = True
        await stop_process(self._proc)
        if self._reader:
            await self._reader
        self._stopping = False
        await self.start(replace(self._spec, resume_id=self._session_id), message)

    async def stop(self) -> None:
        self._stopping = True
        if self._proc and self._proc.stdin and not self._proc.stdin.is_closing():
            self._proc.stdin.close()
        await stop_process(self._proc)
        if self._reader:
            await self._reader
        self._queue.close()

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._queue.consume()
