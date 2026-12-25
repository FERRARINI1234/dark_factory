from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dark_factory.providers.base import AdapterEvent, SessionSpec
from dark_factory.providers.isolation import Boundary, IsolationLevel
from dark_factory.providers.per_turn import PerTurnAdapter

_SESSION_KEYS = ("session_id", "sessionId", "chat_id", "chatId")


def _session(event: dict[str, Any]) -> str | None:
    for key in _SESSION_KEYS:
        if event.get(key):
            return str(event[key])
    return None


def _tokens(usage: dict[str, Any]) -> tuple[int, int, int]:
    tokens_in = int(usage.get("input_tokens", usage.get("inputTokens", 0)) or 0)
    tokens_out = int(usage.get("output_tokens", usage.get("outputTokens", 0)) or 0)
    cache = int(usage.get("cache_read_input_tokens", usage.get("cacheReadTokens", 0)) or 0)
    cache += int(usage.get("cache_creation_input_tokens", usage.get("cacheWriteTokens", 0)) or 0)
    return tokens_in, tokens_out, cache


def _tool(call: dict[str, Any]) -> tuple[str, Any]:
    """{"shellToolCall": {"args": {...}}} -> ("shell", args); an MCP call carries the tool name in its args."""
    for key, value in call.items():
        if key.endswith("ToolCall") and isinstance(value, dict):
            args = value.get("args") or {}
            name = key.removesuffix("ToolCall")
            target = args.get("toolName") or args.get("name") if isinstance(args, dict) else None
            return (f"{name}:{target}" if target else name), args
    return "tool", call


def translate(event: dict[str, Any]) -> list[AdapterEvent]:
    """Translates the Cursor CLI stream-json (system, user, thinking, assistant, tool_call, result).
    The result's usage ADDS UP every model call in the turn (each tool step resends the context), so it does not
    measure the window: the adapter reports no context and Cursor manages its own window. There is no dollar cost
    either (subscription): the orchestrator estimates it from the FACTORY.md prices, or records 0."""
    kind = event.get("type")
    if kind == "system":
        return [AdapterEvent("session", {"session_id": _session(event), "model": event.get("model")})]
    if kind == "assistant":
        msg = event.get("message") or {}
        content = msg.get("content")
        texts = (
            [content]
            if isinstance(content, str)
            else [b.get("text", "") for b in content or [] if b.get("type") == "text"]
        )
        return [AdapterEvent("text", {"text": t}) for t in texts if t]
    if kind == "tool_call":
        if event.get("subtype") != "started":
            return []
        name, args = _tool(event.get("tool_call") or {})
        return [AdapterEvent("tool", {"name": name, "input": args})]
    if kind == "result":
        tokens_in, tokens_out, cache = _tokens(event.get("usage") or {})
        cost = event.get("total_cost_usd")
        events = []
        if tokens_in or tokens_out or cache:
            events.append(AdapterEvent("usage", tokens_in=tokens_in, tokens_out=tokens_out, tokens_cache=cache))
        data = {"result": event.get("result"), "error": bool(event.get("is_error")), "session_id": _session(event)}
        events.append(AdapterEvent("turn_end", data, cost_usd=float(cost) if cost is not None else None))
        return events
    return []


class CursorAdapter(PerTurnAdapter):
    """One `agent -p` process per turn; the conversation continues with `--resume <chatId>`.
    Cursor's workspace is the session folder in .runtime (with its own .cursor/mcp.json, so agents running in
    parallel never swap tokens); the worktree folder is added with --add-dir."""

    name = "cursor"

    def __init__(self, binary: str = "agent") -> None:
        super().__init__(binary)

    def arguments(self, spec: SessionSpec, message: str) -> list[str]:
        args = [self.binary, "-p", "--output-format", "stream-json", "--model", spec.model]
        args += [
            "--force",
            "--trust",
            "--approve-mcps",
            "--workspace",
            str(spec.dir_runtime),
            "--add-dir",
            str(spec.cwd),
        ]
        if spec.boundary is not None and spec.boundary.level is IsolationLevel.SANDBOX:
            args += ["--sandbox", "enabled"]
        if self._session_id:
            args += ["--resume", self._session_id]
        return [*args, "--", message]  # without --, a message that starts with - would be read as an option

    def translate_event(self, raw: dict[str, Any]) -> list[AdapterEvent]:
        return translate(raw)

    def prepare(self, spec: SessionSpec) -> None:
        self._write_mcp(spec)

    def initial_message(self, spec: SessionSpec, message: str) -> str:
        if spec.resume_id:
            return message
        return f"{spec.context_md.read_text(encoding='utf-8')}\n\n---\n\n{message}"

    def process_folder(self, spec: SessionSpec) -> Path:
        return spec.dir_runtime

    def _write_mcp(self, spec: SessionSpec) -> None:
        folder = spec.dir_runtime / ".cursor"
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / "mcp.json"
        file.write_text(json.dumps({"mcpServers": spec.mcp_servers}, indent=2), encoding="utf-8")
        file.chmod(0o600)
        boundary = spec.boundary or Boundary(IsolationLevel.NONE, spec.cwd, spec.dir_runtime, ())
        (folder / "cli.json").write_text(json.dumps(boundary.cursor_rules(spec.deny_commands), indent=2))
