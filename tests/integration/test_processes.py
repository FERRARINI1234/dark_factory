"""Real processes: the session's process group, orphan sessions and the `serve` record (serve.json)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.orchestrator.processes import ServeRecord, alive, close_orphan_sessions
from dark_factory.providers.base import (
    AGENT_VARIABLE,
    process_identity,
    start_process,
    stop_process,
)
from dark_factory.store.factory_store import FactoryStore
from tests.support.session import session_spec

pytestmark = pytest.mark.posix

PARENT_WITH_CHILD = "sleep 60 & echo $!; wait"


def _died(pid: int, deadline: float = 5.0) -> bool:
    limit = time.monotonic() + deadline
    while time.monotonic() < limit:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


class Processes:
    """Real processes created by the test, each in its own group; all of them die at teardown."""

    def __init__(self) -> None:
        self._created: list[subprocess.Popen[str]] = []
        self._groups: list[int] = []

    def start(self, *command: str, **options: Any) -> subprocess.Popen[str]:
        proc = subprocess.Popen(list(command), start_new_session=True, text=True, **options)
        self._created.append(proc)
        return proc

    def kill_at_end(self, group: int) -> None:
        """For processes the test did not create with `start` (for example, through `start_process`)."""
        self._groups.append(group)

    def close(self) -> None:
        for group in [*self._groups, *(p.pid for p in self._created)]:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(group, signal.SIGKILL)
        for proc in self._created:
            proc.wait(5)

    def fake_serve(self) -> subprocess.Popen[str]:
        """Any live process to play the `serve` registered in serve.json."""
        # "serve" on the command line: the record checks that the pid is still a serve
        return self.start(sys.executable, "-c", "import time; time.sleep(60)", "dark-factory", "serve")

    def loose_session(self, runtime: Path, agent: str, agent_env: str) -> tuple[subprocess.Popen[str], int]:
        """A provider "session" that outlived the serve: a shell in its own group with one child.

        Writes the process identity (pid and creation time, as `start_process` does) to
        `.runtime/sessions/<agent>/pid` and returns `(shell, child_pid)`.
        """
        proc = self.start(
            "sh", "-c", PARENT_WITH_CHILD, env={**os.environ, AGENT_VARIABLE: agent_env}, stdout=subprocess.PIPE
        )
        assert proc.stdout is not None
        child = int(proc.stdout.readline())
        folder = runtime / "sessions" / agent
        folder.mkdir(parents=True)
        (folder / "pid").write_text(process_identity(proc.pid))
        return proc, child


@pytest.fixture
def processes() -> Iterator[Processes]:
    p = Processes()
    yield p
    p.close()


async def test_stopping_a_process_kills_the_whole_group_including_children(
    tmp_path: Path, processes: Processes
) -> None:
    proc = await start_process(
        session_spec(tmp_path), "sh", "-c", PARENT_WITH_CHILD, cwd=tmp_path, stdout=asyncio.subprocess.PIPE
    )
    processes.kill_at_end(proc.pid)
    assert proc.stdout is not None
    child = int(await proc.stdout.readline())
    assert (tmp_path / "rt" / "pid").read_text().split()[0] == str(proc.pid)
    await stop_process(proc, wait=2)
    assert _died(child)


def test_orphan_agent_sessions_are_closed_and_foreign_processes_are_not(tmp_path: Path, processes: Processes) -> None:
    """The "foreign" ones have a registered pid, but the pid was reused: one was born at another time, the other
    lacks the agent marker in its environment (that proof only holds where the system exposes the environment)."""
    runtime = tmp_path / ".runtime"
    orphan, child = processes.loose_session(runtime, "u1", "u1")
    other_time, _ = processes.loose_session(runtime, "u2", "u2")
    (runtime / "sessions" / "u2" / "pid").write_text(f"{other_time.pid} 12.0")
    no_marker, _ = processes.loose_session(runtime, "u3", "something-else")
    closed = close_orphan_sessions(runtime)
    assert "u1" in closed and "u2" not in closed
    orphan.wait(5)
    assert _died(child)
    assert other_time.poll() is None
    if sys.platform.startswith("linux"):
        assert "u3" not in closed and no_marker.poll() is None
    assert not list((runtime / "sessions").glob("*/pid"))


def test_pid_in_the_old_number_only_format_is_still_recognized(tmp_path: Path, processes: Processes) -> None:
    runtime = tmp_path / ".runtime"
    orphan, child = processes.loose_session(runtime, "u1", "u1")
    (runtime / "sessions" / "u1" / "pid").write_text(str(orphan.pid))
    if sys.platform.startswith("linux"):
        assert close_orphan_sessions(runtime) == ["u1"]
        assert _died(child)


def test_claude_process_without_the_factory_marker_survives_cleanup_and_stop(
    factory: FactoryStore, processes: Processes, tmp_path: Path
) -> None:
    """Principle P1: a Claude Code session opened outside the factory is never closed by it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").symlink_to(Path(sys.executable))
    from_outside = processes.start(str(bin_dir / "claude"), "-c", "import time; time.sleep(60)")
    close_orphan_sessions(factory.runtime)
    CliRunner().invoke(app, ["stop", "-f", str(factory.root)])
    time.sleep(0.2)
    assert from_outside.poll() is None and alive(from_outside.pid)


def test_without_serve_json_there_is_no_active_serve_and_stop_does_nothing(tmp_path: Path) -> None:
    r = ServeRecord(tmp_path)
    assert r.active() is None and not r.stop()


def test_registered_serve_is_active_with_pid_and_port(tmp_path: Path) -> None:
    r = ServeRecord(tmp_path)
    r.register(7999)
    active = r.active()
    assert active is not None and active.pid == os.getpid() and active.port == 7999


def test_remove_deletes_the_record_of_the_current_process(tmp_path: Path) -> None:
    r = ServeRecord(tmp_path)
    r.register(7999)
    r.remove()
    assert not (tmp_path / "serve.json").exists()


def test_serve_json_of_a_dead_process_does_not_count_as_active(tmp_path: Path) -> None:
    dead = subprocess.Popen(["true"])
    dead.wait()
    (tmp_path / "serve.json").write_text(json.dumps({"pid": dead.pid, "port": 1}))
    assert ServeRecord(tmp_path).active() is None


def test_stop_brings_down_the_serve_and_deletes_the_record(tmp_path: Path, processes: Processes) -> None:
    serve = processes.fake_serve()
    (tmp_path / "serve.json").write_text(json.dumps({"pid": serve.pid, "port": 7999}))
    assert ServeRecord(tmp_path).stop(deadline_s=2)
    assert serve.wait(5) is not None and not (tmp_path / "serve.json").exists()


@pytest.fixture
def running_serve(factory: FactoryStore, processes: Processes) -> subprocess.Popen[str]:
    """A live process registered as the `serve` of `factory`."""
    serve = processes.fake_serve()
    factory.runtime.mkdir(exist_ok=True)
    (factory.runtime / "serve.json").write_text(json.dumps({"pid": serve.pid, "port": 7999}))
    return serve


def test_cli_serve_refuses_to_start_a_second_instance(
    factory: FactoryStore, running_serve: subprocess.Popen[str]
) -> None:
    r = CliRunner().invoke(app, ["serve", "-f", str(factory.root)])
    assert r.exit_code == 1 and "already running" in r.output


def test_cli_stop_brings_down_the_running_serve(factory: FactoryStore, running_serve: subprocess.Popen[str]) -> None:
    r = CliRunner().invoke(app, ["stop", "-f", str(factory.root)])
    assert r.exit_code == 0 and "Factory stopped" in r.output
    assert running_serve.wait(5) is not None


def test_cli_stop_without_serve_says_it_is_not_running(factory: FactoryStore) -> None:
    assert "not running" in CliRunner().invoke(app, ["stop", "-f", str(factory.root)]).output


def test_serve_json_with_a_pid_reused_by_another_process_does_not_count(tmp_path: Path, processes: Processes) -> None:
    """The serve died with kill -9 and its pid went to another program: stop must not kill that program."""
    foreign = processes.start("sleep", "60")
    (tmp_path / "serve.json").write_text(json.dumps({"pid": foreign.pid, "port": 7999}))
    assert ServeRecord(tmp_path).active() is None
    assert not ServeRecord(tmp_path).stop(deadline_s=1)
    assert foreign.poll() is None


def test_remove_tolerates_a_corrupted_serve_json(tmp_path: Path) -> None:
    (tmp_path / "serve.json").write_text("{broken")
    ServeRecord(tmp_path).remove()
