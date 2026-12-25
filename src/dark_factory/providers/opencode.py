"""OpenCode adapter (`opencode run --format json`), validated with 1.17.7 (docs/ISOLATION.md).

One process per turn; the conversation continues with `--session <id>`. The session configuration (MCPs,
permission rules and the agent's context as `instructions`) goes into its own opencode.json in the session folder,
pointed to by OPENCODE_CONFIG. The model uses OpenCode's format, `provider/model`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from dark_factory.providers.base import AdapterEvent, SessionSpec
from dark_factory.providers.isolation import Boundary, IsolationLevel
from dark_factory.providers.per_turn import PerTurnAdapter

STEP_WITH_TOOL = "tool-calls"


def translate(event: dict[str, Any], turn_cost: float) -> tuple[list[AdapterEvent], float]:
    """Translates the OpenCode JSON stream (step_start, text, tool_use, step_finish, error).
    Each model call is a step; a step that does not end by asking for tools ends the turn. Cost comes per step
    and is added up until the end of the turn."""
    kind = event.get("type")
    part = event.get("part") or {}
    if kind == "step_start":
        return [AdapterEvent("session", {"session_id": event.get("sessionID"), "model": None})], turn_cost
    if kind == "text":
        text = part.get("text") or ""
        return ([AdapterEvent("text", {"text": text})] if text else []), turn_cost
    if kind == "tool_use":
        state = part.get("state") or {}
        return [AdapterEvent("tool", {"name": part.get("tool"), "input": state.get("input")})], turn_cost
    if kind == "step_finish":
        tokens = part.get("tokens") or {}
        cache = tokens.get("cache") or {}
        tokens_in = int(tokens.get("input", 0) or 0)
        cached = int(cache.get("read", 0) or 0) + int(cache.get("write", 0) or 0)
        usage = AdapterEvent(
            "usage",
            tokens_in=tokens_in,
            tokens_out=int(tokens.get("output", 0) or 0) + int(tokens.get("reasoning", 0) or 0),
            tokens_cache=cached,
            context=tokens_in + cached,
        )
        turn_cost += float(part.get("cost") or 0.0)
        if part.get("reason") == STEP_WITH_TOOL:
            return [usage], turn_cost
        end = AdapterEvent("turn_end", {"error": False, "session_id": event.get("sessionID")}, cost_usd=turn_cost)
        return [usage, end], 0.0
    if kind == "error":
        error = event.get("error") or {}
        message = (error.get("data") or {}).get("message") or error.get("name") or "OpenCode error"
        return [AdapterEvent("error", {"message": message})], turn_cost
    return [], turn_cost


def git_root(folder: Path) -> Path:
    """The project root for OpenCode: the git repository above the folder, or the folder itself outside git."""
    output = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    return Path(output.stdout.strip()) if output.returncode == 0 else folder


class OpenCodeAdapter(PerTurnAdapter):
    name = "opencode"

    def __init__(self, binary: str = "opencode") -> None:
        super().__init__(binary)
        self._turn_cost = 0.0

    def arguments(self, spec: SessionSpec, message: str) -> list[str]:
        # No permission prompts (nobody is there to answer); whatever the rules deny stays denied.
        args = [self.binary, "run", "--format", "json", "-m", spec.model, "--dangerously-skip-permissions"]
        if self._session_id:
            args += ["--session", self._session_id]
        return [*args, "--", message]  # without --, a message that starts with - would be read as an option

    def translate_event(self, raw: dict[str, Any]) -> list[AdapterEvent]:
        events, self._turn_cost = translate(raw, self._turn_cost)
        return events

    def configuration(self, spec: SessionSpec) -> dict[str, Any]:
        boundary = spec.boundary or Boundary(IsolationLevel.NONE, spec.cwd, spec.dir_runtime, ())
        mcps = {
            name: {"type": "remote", "url": s["url"], "enabled": True}
            if "url" in s
            else {"type": "local", "command": [s["command"], *s.get("args", [])], "enabled": True}
            for name, s in spec.mcp_servers.items()
        }
        return {
            "$schema": "https://opencode.ai/config.json",
            "instructions": [str(spec.context_md)],
            "mcp": mcps,
            "permission": boundary.opencode_permissions(spec.deny_commands, git_root(spec.cwd)),
        }

    def prepare(self, spec: SessionSpec) -> None:
        spec.dir_runtime.mkdir(parents=True, exist_ok=True)
        file = spec.dir_runtime / "opencode.json"
        file.write_text(json.dumps(self.configuration(spec), indent=2), encoding="utf-8")
        file.chmod(0o600)

    def env(self, spec: SessionSpec) -> dict[str, str]:
        return {"OPENCODE_CONFIG": str(spec.dir_runtime / "opencode.json")}
