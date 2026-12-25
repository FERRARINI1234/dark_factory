from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.store import jsonl_io


@dataclass
class AgentState:
    status: str = "idle"
    current_task: str | None = None
    context: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    active_seconds: float = 0.0
    turn_since: datetime | None = None
    session_id: str | None = None


@dataclass
class Telemetry:
    """In-memory index (live state per agent and accumulated cost), rebuilt from .runtime/traces."""

    folder: Path
    agents: dict[str, AgentState] = field(default_factory=lambda: defaultdict(AgentState))
    cost_per_spec: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    @classmethod
    def load(cls, runtime: Path) -> Telemetry:
        t = cls(runtime / "traces")
        for file in sorted(t.folder.glob("*.jsonl")) if t.folder.exists() else []:
            for span in jsonl_io.read(file):
                t._accumulate(span)
        return t

    def _accumulate(self, span: dict[str, Any]) -> None:
        state = self.agents[span["agent"]]
        state.tokens += int(span.get("tokens_in", 0)) + int(span.get("tokens_out", 0))
        state.cost_usd += float(span.get("cost_usd", 0.0))
        state.active_seconds += float(span.get("duration_s", 0.0))
        if span.get("spec"):
            self.cost_per_spec[span["spec"]] += float(span.get("cost_usd", 0.0))

    def record_span(self, span: dict[str, Any]) -> None:
        span.setdefault("at", datetime.now().astimezone().isoformat())
        jsonl_io.append(self.folder / f"{span['at'][:10]}.jsonl", span)
        self._accumulate(span)

    @property
    def total_cost(self) -> float:
        return sum(e.cost_usd for e in self.agents.values())

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            uuid: {**asdict(e), "turn_since": e.turn_since.isoformat() if e.turn_since else None}
            for uuid, e in self.agents.items()
        }
