"""The factory's processes on the system: the running `serve` and the provider sessions it opened.
Uses psutil so it works on both Linux and macOS."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from dark_factory.providers.base import AGENT_VARIABLE

SERVE_FILE = "serve.json"
SESSION_PID_FILE = "pid"


def alive(pid: int) -> bool:
    """The process exists and has not finished (a zombie, waiting for its parent to reap it, counts as finished)."""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


@dataclass(frozen=True, slots=True)
class ServeRunning:
    pid: int
    port: int


class ServeRecord:
    """`.runtime/serve.json`: prevents two `serve` processes on one factory and tells `stop` and the CLI where it is."""

    def __init__(self, runtime: Path) -> None:
        self.file = runtime / SERVE_FILE

    def active(self) -> ServeRunning | None:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            s = ServeRunning(int(data["pid"]), int(data["port"]))
        except (OSError, ValueError, KeyError):
            return None
        return s if alive(s.pid) and _is_serve(s.pid) else None

    def register(self, port: int) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")

    def remove(self) -> None:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            if json.loads(self.file.read_text(encoding="utf-8")).get("pid") == os.getpid():
                self.file.unlink()

    def stop(self, deadline_s: float = 15.0) -> bool:
        """SIGTERM to the serve and, after the deadline, SIGKILL. False when no serve was running."""
        s = self.active()
        if s is None:
            return False
        os.kill(s.pid, signal.SIGTERM)
        limit = time.monotonic() + deadline_s
        while alive(s.pid) and time.monotonic() < limit:
            time.sleep(0.2)
        if alive(s.pid):
            with contextlib.suppress(ProcessLookupError):
                os.kill(s.pid, signal.SIGKILL)
        with contextlib.suppress(FileNotFoundError):
            self.file.unlink()
        return True


def _is_serve(pid: int) -> bool:
    """Check through the command line that the pid is still a `serve` (a dead serve's pid may have been reused by
    another process). Without access to the command line, trust the pid."""
    if pid == os.getpid():
        return True
    try:
        return "serve" in psutil.Process(pid).cmdline()
    except psutil.AccessDenied:
        return True
    except psutil.NoSuchProcess:
        return False


def _of_agent(pid: int, agent_uuid: str, created_at: float | None) -> bool:
    """Check that the pid is still the agent's session, not another process that reused the pid.

    The creation time saved with the pid decides (works on Linux and macOS). The environment is the second
    proof: when the system lets us read it (macOS usually hides other processes' environment), it must carry the
    agent's marker."""
    try:
        proc = psutil.Process(pid)
        if created_at is not None and abs(proc.create_time() - created_at) > 1:
            return False
        env = proc.environ()
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return created_at is not None
    if not env:
        return created_at is not None
    return env.get(AGENT_VARIABLE) == agent_uuid


def _read_identity(file: Path) -> tuple[int, float | None]:
    """`<pid>` (old format) or `<pid> <created_at>`; (0, None) if unreadable."""
    try:
        parts = file.read_text(encoding="utf-8").split()
        return int(parts[0]), float(parts[1]) if len(parts) > 1 else None
    except (OSError, ValueError, IndexError):
        return 0, None


def close_orphan_sessions(runtime: Path) -> list[str]:
    """Kill the process group of sessions that outlived a serve that went down (kill -9, machine crash)."""
    closed: list[str] = []
    for file in sorted((runtime / "sessions").glob(f"*/{SESSION_PID_FILE}")):
        agent_uuid = file.parent.name
        pid, created_at = _read_identity(file)
        if pid and alive(pid) and _of_agent(pid, agent_uuid, created_at):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
            closed.append(agent_uuid)
        file.unlink(missing_ok=True)
    return closed
