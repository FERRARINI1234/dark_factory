"""Antigravity adapter (`agy acp`, the Agent Client Protocol), validated with 1.6.4 (docs/ISOLATION.md).

`agy -p` loads no MCP server, so the factory talks ACP: one live process per session, the factory's MCP and the
agent's in `session/new`, the composed context appended to the system prompt, `session/load` to resume. The
agent asks the factory before running a command, and the factory refuses the denied ones. Its file tools ignore
those answers outside the workspace, so at the `rules` level it runs in the system sandbox (`effective_level`).
"""

from __future__ import annotations

import re
from typing import Any

from dark_factory.providers.base import AdapterEvent

FINISHED = ("end_turn", "cancelled")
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
