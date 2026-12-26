"""Provider contract check: one minimal real turn, resuming the session, and the cost.

The CLIs' stream format changes between versions. `dark-factory check-providers` runs this against the installed
CLI, and the version that passes is saved in `~/.dark_factory/providers.json`, where `doctor` compares it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dark_factory.domain.models import Provider
from dark_factory.providers.antigravity import AntigravityAdapter
from dark_factory.providers.base import AdapterEvent, ProviderAdapter, SessionSpec
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.opencode import OpenCodeAdapter
from dark_factory.store import registry
from dark_factory.telemetry import pricing

PROMPT = "Reply with just the word: ready"
MAX_COST_USD = 0.05
TURN_DEADLINE_S = 180.0
DEFAULT_MODEL = {
    Provider.CLAUDE: "claude-haiku-5-5",
    Provider.CURSOR: "composer-2.5",
    Provider.OPENCODE: "anthropic/claude-haiku-5-5",
    Provider.ANTIGRAVITY: "gemini-4-hydrogen-low",
}
DEFAULT_BINARY = {
    Provider.CLAUDE: "claude",
    Provider.CURSOR: "agent",
    Provider.OPENCODE: "opencode",
    Provider.ANTIGRAVITY: "agy",
}
FILE = "providers.json"


@dataclass
class Turn:
    text: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    session_id: str | None = None
    finished: bool = False


@dataclass
class Check:
    provider: Provider
    version: str
    problems: list[str] = field(default_factory=list)
    cost_usd: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.problems


ADAPTERS: dict[Provider, Callable[[str], ProviderAdapter]] = {
    Provider.CLAUDE: ClaudeAdapter,
    Provider.CURSOR: CursorAdapter,
    Provider.OPENCODE: OpenCodeAdapter,
    Provider.ANTIGRAVITY: AntigravityAdapter,
}


def _adapter(provider: Provider, binary: str) -> ProviderAdapter:
    return ADAPTERS[provider](binary)


def installed_version(binary: str) -> str:
    try:
        output = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r"\d+(?:\.\d+)+(?:-\w+)?", output)
    return found.group(0) if found else output.strip()


async def _turn(adapter: ProviderAdapter, spec: SessionSpec, model: str) -> Turn:
    t = Turn()
    tokens_in = tokens_out = 0
    await adapter.start(spec, PROMPT)

    async def consume() -> None:
        nonlocal tokens_in, tokens_out
        ev: AdapterEvent
        async for ev in adapter.events():
            if ev.kind == "text":
                t.text += str(ev.data.get("text", ""))
            elif ev.kind == "usage":
                tokens_in += ev.tokens_in
                tokens_out += ev.tokens_out
            elif ev.kind == "turn_end":
                t.cost_usd = (
                    ev.cost_usd if ev.cost_usd is not None else pricing.estimate(model, tokens_in, tokens_out, 0, {})
                )
                t.finished = True
                return
            elif ev.kind == "closed":
                return

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(consume(), TURN_DEADLINE_S)
    t.tokens = tokens_in + tokens_out
    t.session_id = adapter.session_id
    await adapter.stop()
    return t


async def check(provider: Provider, folder: Path, binary: str | None = None, model: str | None = None) -> Check:
    """Two turns: a new one and another resuming the same session. Each problem names the missing field."""
    binary = binary or DEFAULT_BINARY[provider]
    model = model or DEFAULT_MODEL[provider]
    v = Check(provider, installed_version(binary))
    folder.mkdir(parents=True, exist_ok=True)
    context = folder / "context.md"
    context.write_text("Dark Factory contract check. Keep your answer short.\n", encoding="utf-8")
    spec = SessionSpec("contract-check", folder, model, context, folder / "rt", {})
    first = await _turn(_adapter(provider, binary), spec, model)
    v.problems += _verify(first, "1st turn")
    if first.session_id:
        resumed = await _turn(_adapter(provider, binary), _resume(spec, first.session_id), model)
        v.problems += _verify(resumed, "resumed turn")
        if resumed.session_id != first.session_id:
            v.problems.append(
                f"resumed turn: session_id changed ({first.session_id} → {resumed.session_id}); --resume did not work"
            )
        v.cost_usd = first.cost_usd + resumed.cost_usd
    else:
        v.cost_usd = first.cost_usd
    if v.cost_usd > MAX_COST_USD:
        v.problems.append(f"cost US$ {v.cost_usd:.4f} is above the US$ {MAX_COST_USD} limit")
    return v


def _resume(spec: SessionSpec, session_id: str) -> SessionSpec:
    return SessionSpec(spec.agent_uuid, spec.cwd, spec.model, spec.context_md, spec.dir_runtime, {}, session_id)


def _verify(t: Turn, label: str) -> list[str]:
    problems = []
    if not t.finished:
        problems.append(f"{label}: the turn did not end (no turn_end event: did the stream's 'result' change?)")
    if not t.text.strip():
        problems.append(f"{label}: no response text (did the stream's text field change?)")
    if t.tokens <= 0:
        problems.append(f"{label}: no token usage (did the stream's 'usage' field change?)")
    if not t.session_id:
        problems.append(f"{label}: no session_id (did the stream's 'session_id' field change?)")
    return problems


def write_validated(v: Check) -> None:
    file = registry.home() / FILE
    data = read_validated()
    data[v.provider.value] = {"version": v.version, "validated_at": datetime.now().astimezone().isoformat()}
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data, indent=2), encoding="utf-8")


def read_validated() -> dict[str, dict[str, str]]:
    try:
        data = json.loads((registry.home() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
