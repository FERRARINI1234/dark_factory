from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SessionState:
    """What outlives the session and the process: how to resume it and whether the agent is stuck."""

    session_id: str | None = None
    last_entry: str | None = None
    attempts: int = 0
    in_turn: bool = False  # True from sending until the turn ends: if the process dies here, the turn was lost
    stuck: bool = False
    reason: str | None = None


class SessionStates:
    """One state.json per agent in .runtime/sessions/<uuid>/."""

    def __init__(self, runtime: Path) -> None:
        self.folder = runtime / "sessions"

    def _file(self, uuid: str) -> Path:
        return self.folder / uuid / "state.json"

    def read(self, uuid: str) -> SessionState:
        file = self._file(uuid)
        if not file.exists():
            return SessionState()
        data = json.loads(file.read_text(encoding="utf-8"))
        return SessionState(**{k: v for k, v in data.items() if k in SessionState.__dataclass_fields__})

    def write(self, uuid: str, state: SessionState) -> None:
        file = self._file(uuid)
        file.parent.mkdir(parents=True, exist_ok=True)
        temp = file.with_suffix(".tmp")
        temp.write_text(json.dumps(asdict(state), ensure_ascii=False), encoding="utf-8")
        temp.replace(file)

    def update(self, uuid: str, **changes: object) -> SessionState:
        new_one = replace(self.read(uuid), **changes)  # type: ignore[arg-type]
        self.write(uuid, new_one)
        return new_one

    def stuck_items(self) -> dict[str, str]:
        if not self.folder.exists():
            return {}
        output = {}
        for file in self.folder.glob("*/state.json"):
            state = self.read(file.parent.name)
            if state.stuck:
                output[file.parent.name] = state.reason or ""
        return output
