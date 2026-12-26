"""Agent Client Protocol (ACP) client: JSON-RPC 2.0, one message per line, over the agent's stdin and stdout.

The factory is the client. It sends requests (`initialize`, `session/new`, `session/prompt`...) and notifications
(`session/cancel`); the agent sends notifications (`session/update`) and requests of its own
(`session/request_permission`), which the factory answers. Validated with `agy acp` 1.6.4.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

from dark_factory.providers.base import read_ndjson

UpdateHandler = Callable[[dict[str, Any]], None]
RequestHandler = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]]


class AcpError(RuntimeError):
    """The agent answered a request with an error, or went away before answering."""


class AcpConnection:
    def __init__(self, proc: asyncio.subprocess.Process, on_update: UpdateHandler, on_request: RequestHandler) -> None:
        self._proc = proc
        self._on_update = on_update
        self._on_request = on_request
        self._next_id = 0
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._answers: set[asyncio.Task[None]] = set()

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        waiting: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[self._next_id] = waiting
        await self._write({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params})
        return await waiting

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def run(self) -> None:
        """Reads until the agent closes its output; then every pending request fails."""
        assert self._proc.stdout is not None
        async for message in read_ndjson(self._proc.stdout):
            self._dispatch(message)
        for waiting in self._waiting.values():
            if not waiting.done():
                waiting.set_exception(AcpError("the agent closed the connection"))
        self._waiting.clear()

    def _dispatch(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:
            waiting = self._waiting.pop(message.get("id"), None)  # type: ignore[arg-type]
            if waiting is None or waiting.done():
                return
            if "error" in message:
                error = message["error"] or {}
                waiting.set_exception(AcpError(str(error.get("message") or error)))
            else:
                waiting.set_result(message.get("result") or {})
        elif "id" in message:
            task = asyncio.create_task(self._answer(message["id"], method, message.get("params") or {}))
            self._answers.add(task)
            task.add_done_callback(self._answers.discard)
        elif method == "session/update":
            self._on_update((message.get("params") or {}).get("update") or {})

    async def _answer(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        try:
            result = await self._on_request(method, params)
        except Exception as exc:
            reply: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": str(exc)}}
        else:
            if result is None:
                reply = {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"{method}?"}}
            else:
                reply = {"jsonrpc": "2.0", "id": request_id, "result": result}
        with contextlib.suppress(ConnectionError, RuntimeError):
            await self._write(reply)

    async def _write(self, message: dict[str, Any]) -> None:
        stdin = self._proc.stdin
        if stdin is None or stdin.is_closing():
            raise AcpError("the agent's input is closed")
        stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
        await stdin.drain()
