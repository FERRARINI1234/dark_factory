"""Antigravity adapter (`agy acp`, the Agent Client Protocol), validated with 1.6.4 (docs/ISOLATION.md).

`agy -p` loads no MCP server, so the factory talks ACP: one live process per session, the factory's MCP and the
agent's in `session/new`, the composed context appended to the system prompt, `session/load` to resume. The
agent asks the factory before running a command, and the factory refuses the denied ones. Its file tools ignore
those answers outside the workspace, so at the `rules` level it runs in the system sandbox (`effective_level`).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from typing import Any

from dark_factory.providers.acp import AcpConnection, AcpError
from dark_factory.providers.base import AdapterEvent, EventQueue, SessionSpec, start_process, stop_process
from dark_factory.providers.isolation import IsolationLevel, sandboxed

FINISHED = ("end_turn", "cancelled")
STATE_HOME = (".gemini", ".config/antigravity")
"""Where `agy` keeps its login, conversations and logs: writable inside the sandbox."""
_SEPARATORS = re.compile(r"&&|\|\||[;|\n]")


class TurnTranslator:
    """Turns `session/update` notifications and the `session/prompt` result into factory events.

    Text comes in small chunks: it is kept and sent as one `text` event before a tool call or at the end of the
    turn. The window in use comes from `usage_update.used`; tokens come with the prompt result. There is no cost in
    dollars (subscription): the orchestrator estimates it from the FACTORY.md prices."""

    def __init__(self) -> None:
        self._text: list[str] = []
        self._context: int | None = None
        self._tools: set[str] = set()

    def update(self, update: dict[str, Any]) -> list[AdapterEvent]:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            if content.get("type") == "text" and content.get("text"):
                self._text.append(content["text"])
            return []
        if kind == "usage_update":
            if isinstance(update.get("used"), int):
                self._context = update["used"]
            return []
        if kind == "tool_call" and update.get("toolCallId") not in self._tools:
            self._tools.add(update.get("toolCallId") or "")
            name = update.get("name") or update.get("title") or "tool"
            return [*self._flush(), AdapterEvent("tool", {"name": name, "input": update.get("rawInput")})]
        return []

    def finish(self, result: dict[str, Any], session_id: str | None) -> list[AdapterEvent]:
        usage = result.get("usage") or {}
        tokens_in = int(usage.get("inputTokens", 0) or 0)
        cache = int(usage.get("cachedReadTokens", 0) or 0) + int(usage.get("cachedWriteTokens", 0) or 0)
        events = [
            *self._flush(),
            AdapterEvent(
                "usage",
                tokens_in=tokens_in,
                tokens_out=int(usage.get("outputTokens", 0) or 0) + int(usage.get("thoughtTokens", 0) or 0),
                tokens_cache=cache,
                context=self._context,
            ),
        ]
        reason = result.get("stopReason")
        events.append(AdapterEvent("turn_end", {"error": reason not in FINISHED, "session_id": session_id}))
        self._tools.clear()
        return events

    def _flush(self) -> list[AdapterEvent]:
        text, self._text = "".join(self._text), []
        return [AdapterEvent("text", {"text": text})] if text.strip() else []


def decide(tool_call: dict[str, Any], deny_commands: tuple[str, ...]) -> bool:
    """True allows the call. Only commands are judged: a part of the command line (split at `;`, `&&`, `||`, `|`
    and line breaks) that is a denied command, or starts with one followed by a space, is refused."""
    if tool_call.get("kind") != "execute":
        return True
    raw = tool_call.get("rawInput") or {}
    line = str(raw.get("CommandLine") or raw.get("command") or tool_call.get("title") or "")
    for part in _SEPARATORS.split(line):
        command = " ".join(part.split())
        if any(command == d or command.startswith(f"{d} ") for d in deny_commands):
            return False
    return True


def mcp_servers(servers: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The factory's MCP map ({name: {url} | {command, args, env}}) in the ACP `session/new` format."""
    converted: list[dict[str, Any]] = []
    for name, server in servers.items():
        if "url" in server:
            headers = [{"name": k, "value": str(v)} for k, v in (server.get("headers") or {}).items()]
            converted.append({"type": "http", "name": name, "url": server["url"], "headers": headers})
        else:
            env = [{"name": k, "value": str(v)} for k, v in (server.get("env") or {}).items()]
            converted.append(
                {"name": name, "command": server["command"], "args": list(server.get("args") or []), "env": env}
            )
    return converted


class AntigravityAdapter:
    """A live `agy acp` process: one session, one turn at a time; messages that arrive during a turn wait."""

    name = "antigravity"

    def __init__(self, binary: str = "agy") -> None:
        self.binary = binary
        self._spec: SessionSpec | None = None
        self._session_id: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._connection: AcpConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ready: asyncio.Task[None] | None = None
        self._turn: asyncio.Task[None] | None = None
        self._pending: list[str] = []
        self._translator = TurnTranslator()
        self._queue = EventQueue()
        self._loading = False
        self._stopping = False

    @property
    def session_id(self) -> str | None:
        return self._session_id

    def command(self, spec: SessionSpec) -> list[str]:
        command = [self.binary, "acp"]
        if spec.boundary is not None and spec.boundary.level is IsolationLevel.SANDBOX:
            return sandboxed(spec.boundary, command, STATE_HOME)
        return command

    async def start(self, spec: SessionSpec, first_message: str) -> None:
        self._spec = spec
        sandbox = spec.boundary is not None and spec.boundary.level is IsolationLevel.SANDBOX
        self._proc = await start_process(
            spec,
            *self.command(spec),
            cwd=spec.cwd,
            env={"TMPDIR": str(spec.boundary.temp)} if sandbox and spec.boundary else None,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._connection = AcpConnection(self._proc, self._on_update, self._on_request)
        self._reader = asyncio.create_task(self._read(self._proc, self._connection))
        self._ready = asyncio.create_task(self._open(spec, self._connection))
        self._fire(first_message)

    async def _open(self, spec: SessionSpec, connection: AcpConnection) -> None:
        """Opens or resumes the session; a resume replays the history as updates, which are dropped."""
        await connection.request("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        params: dict[str, Any] = {
            "cwd": str(spec.cwd),
            "mcpServers": mcp_servers(spec.mcp_servers),
            "_meta": {"antigravity": {"systemPrompt": {"append": spec.context_md.read_text(encoding="utf-8")}}},
        }
        if spec.resume_id:
            self._loading = True
            try:
                await connection.request("session/load", {**params, "sessionId": spec.resume_id})
            finally:
                self._loading = False
            self._session_id = spec.resume_id
        else:
            self._session_id = (await connection.request("session/new", params))["sessionId"]
        await connection.request("session/set_model", {"sessionId": self._session_id, "modelId": spec.model})
        self._queue.publish(AdapterEvent("session", {"session_id": self._session_id, "model": spec.model}))

    async def _read(self, proc: asyncio.subprocess.Process, connection: AcpConnection) -> None:
        # stderr is read in parallel: a CLI that writes a lot to it would otherwise fill the pipe and hang
        errors = asyncio.create_task(proc.stderr.read()) if proc.stderr else None
        await connection.run()
        code = await proc.wait()
        error_output = (await errors) if errors else b""
        if self._stopping:
            return
        if code != 0:
            stderr = error_output.decode(errors="replace")[-2000:]
            self._queue.publish(AdapterEvent("error", {"code": code, "stderr": stderr}))
        self._pending.clear()
        self._queue.publish(AdapterEvent("closed", {"code": code, "unexpected": True}))

    def _fire(self, message: str) -> None:
        self._turn = asyncio.create_task(self._run_turn(message))

    async def _run_turn(self, message: str) -> None:
        assert self._connection is not None and self._ready is not None
        try:
            await self._ready
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the session never opened (not signed in, unknown model...): it is over
            if not self._stopping:
                self._stopping = True
                self._queue.publish(AdapterEvent("error", {"message": f"session not opened: {exc}"}))
                self._queue.publish(AdapterEvent("closed", {"code": None, "unexpected": True}))
                await stop_process(self._proc)
            return
        try:
            result = await self._connection.request(
                "session/prompt", {"sessionId": self._session_id, "prompt": [{"type": "text", "text": message}]}
            )
        except AcpError as exc:
            if not self._stopping and self._proc is not None and self._proc.returncode is None:
                self._queue.publish(AdapterEvent("error", {"message": str(exc)}))
                self._queue.publish(AdapterEvent("turn_end", {"error": True, "session_id": self._session_id}))
            return
        for event in self._translator.finish(result, self._session_id):
            self._queue.publish(event)
        if self._pending:
            self._fire("\n\n".join(self._pending))
            self._pending.clear()

    def _on_update(self, update: dict[str, Any]) -> None:
        if self._loading:
            return
        for event in self._translator.update(update):
            self._queue.publish(event)

    async def _on_request(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if method != "session/request_permission":
            return None
        assert self._spec is not None
        wanted = "allow" if decide(params.get("toolCall") or {}, self._spec.deny_commands) else "reject"
        option = next((o for o in params.get("options") or [] if str(o.get("kind", "")).startswith(wanted)), None)
        if option is None:
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    async def send(self, message: str) -> None:
        if self._turn and not self._turn.done():
            self._pending.append(message)
        else:
            self._fire(message)

    async def interrupt(self, message: str) -> None:
        """Cancels the turn in progress; the urgent message goes first in the next turn."""
        if not (self._turn and not self._turn.done()):
            self._fire(message)
            return
        self._pending.insert(0, message)
        if self._connection is not None and self._session_id is not None:
            with contextlib.suppress(AcpError):
                await self._connection.notify("session/cancel", {"sessionId": self._session_id})

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._turn, self._ready):
            if task and not task.done():
                task.cancel()
        await stop_process(self._proc)
        for task in (self._reader, self._turn, self._ready):
            if task:
                with contextlib.suppress(asyncio.CancelledError, AcpError):
                    await task
        self._queue.close()

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._queue.consume()
