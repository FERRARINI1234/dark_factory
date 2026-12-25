from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from dark_factory.domain.models import Checks
from dark_factory.orchestrator.events import Event
from dark_factory.providers.isolation import IsolationLevel, boundary, checks_command, temp_of
from dark_factory.store.factory_store import FactoryStore


class Publisher(Protocol):
    def publish(self, kind: str, **data: Any) -> None: ...


LAST_LINES = 60
FINAL_LIMIT = 4000


@dataclass(frozen=True, slots=True)
class ChecksResult:
    ok: bool
    code: int | None  # None = timed out
    final: str  # last lines of the output, for the message to the agent
    log: Path
    duration_s: float
    timeout_s: int

    def summary(self) -> str:
        reason = f"timed out after {self.timeout_s} s" if self.code is None else f"exited with code {self.code}"
        return f"The checks {reason}. Full log: {self.log}\n\n```\n{self.final}\n```"


def _tail(file: Path) -> str:
    text = file.read_text(encoding="utf-8", errors="replace")
    final = "\n".join(text.splitlines()[-LAST_LINES:])
    return final[-FINAL_LIMIT:]


class RunningChecks:
    """Task checks running right now, by (spec, task) → label. EventBus listener; only exists while serve is running.
    Checks without a task (merge, QA) belong to the spec and are left out."""

    def __init__(self) -> None:
        self._running: dict[tuple[str, str], str] = {}

    def listen(self, ev: Event) -> None:
        if ev.kind not in ("checks_started", "checks", "checks_aborted") or not ev.data.get("task"):
            return
        key = (str(ev.data["spec"]).upper(), str(ev.data["task"]))
        if ev.kind == "checks_started":
            self._running[key] = str(ev.data.get("label", ""))
        else:
            self._running.pop(key, None)

    def now(self) -> dict[tuple[str, str], str]:
        return dict(self._running)


class ChecksRunner:
    """Runs the checks command in a worktree, with a timeout, and writes the log to .runtime/checks/<spec>/."""

    def __init__(
        self,
        runtime: Path,
        events: Publisher | None = None,
        isolation: Callable[[], tuple[IsolationLevel, tuple[str, ...]]] = lambda: (IsolationLevel.NONE, ()),
    ) -> None:
        self.runtime = runtime
        self.events = events
        self.isolation = isolation
        """The factory's isolation level and extra denied paths, read on every run (from the committed FACTORY.md)."""

    async def run(
        self, checks: Checks, folder: Path, spec_id: str, label: str, task: str | None = None
    ) -> ChecksResult:
        if self.events:
            self.events.publish("checks_started", spec=spec_id, task=task, label=label)
        start = time.monotonic()
        try:
            r = await self._run(checks, folder, spec_id, label)
        except BaseException as exc:
            if self.events:  # without this end event, the board would show the checks running forever
                self.events.publish(
                    "checks_aborted",
                    spec=spec_id,
                    task=task,
                    label=label,
                    duration_s=round(time.monotonic() - start, 2),
                    error=f"{type(exc).__name__}: {exc}",
                )
            raise
        if self.events:
            self.events.publish(
                "checks",
                spec=spec_id,
                task=task,
                label=label,
                ok=r.ok,
                code=r.code,
                duration_s=round(r.duration_s, 2),
                log=str(r.log),
            )
        return r

    async def _run(self, checks: Checks, folder: Path, spec_id: str, label: str) -> ChecksResult:
        log = self.runtime / "checks" / spec_id.lower() / f"{label}-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        start = time.monotonic()
        level, extras = self.isolation()
        temp = temp_of(f"checks-{spec_id.lower()}")
        limits = boundary(level, self.runtime.parent, folder, temp, extras)
        env = checks_env(os.environ, checks.env)
        with log.open("wb") as output:
            proc = await asyncio.create_subprocess_exec(
                *checks_command(limits, checks.command),
                cwd=folder,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=output,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
                env={**env, "TMPDIR": str(temp)} if limits.active else env,
            )
            code: int | None
            try:
                code = await asyncio.wait_for(proc.wait(), checks.timeout_s)
            except TimeoutError:
                _kill(proc)
                await proc.wait()
                code = None
            except (
                asyncio.CancelledError
            ):  # serve is stopping: the checks must not keep running orphaned in the worktree
                _kill(proc)
                raise
        return ChecksResult(code == 0, code, _tail(log), log, time.monotonic() - start, checks.timeout_s)


def _kill(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


# The checks run code the agents wrote: they get only what a test suite usually needs, never the factory's tokens
# (GH_TOKEN, Azure PAT, notification URLs, LLM keys). Anything else goes in `checks.env`.
CHECKS_ENV = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LANGUAGE",
        "TERM",
        "TZ",
        "TMPDIR",
        "CI",
        "UV_CACHE_DIR",
        "UV_PYTHON",
        "PIP_CACHE_DIR",
        "PYTHONPATH",
        "PYTHONUTF8",
        "NODE_OPTIONS",
        "NVM_DIR",
        "GOPATH",
        "GOROOT",
        "GOCACHE",
        "GOMODCACHE",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "JAVA_HOME",
    }
)
CHECKS_PREFIXES = ("LC_", "XDG_")


def checks_env(source: Mapping[str, str], extras: tuple[str, ...] = ()) -> dict[str, str]:
    """The allowed variables from `source`, plus the `extras` the factory allows. No VIRTUAL_ENV: the venv is the
    target's, not the factory's."""
    return {k: v for k, v in source.items() if k in CHECKS_ENV or k.startswith(CHECKS_PREFIXES) or k in extras}


def isolation_of(store: FactoryStore) -> Callable[[], tuple[IsolationLevel, tuple[str, ...]]]:
    """Read the isolation level from the committed FACTORY.md (an agent cannot loosen its own sandbox)."""

    def read() -> tuple[IsolationLevel, tuple[str, ...]]:
        f = store.load_committed_factory()
        return IsolationLevel(f.isolation), f.sandbox.deny_read

    return read
