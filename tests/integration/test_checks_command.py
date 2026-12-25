"""Checks: shell commands the factory runs before integrating a task and before the merge."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from dark_factory.domain.models import Checks
from dark_factory.orchestrator.events import EventBus
from dark_factory.quality.checks import FINAL_LIMIT, ChecksRunner, RunningChecks

pytestmark = pytest.mark.posix


async def test_passing_checks_write_the_log_in_the_spec_folder(tmp_path: Path) -> None:
    r = await ChecksRunner(tmp_path / ".runtime").run(Checks("echo all green"), tmp_path, "SPEC-001", "merge")
    assert r.ok and r.code == 0 and "all green" in r.final
    assert r.log.parent == tmp_path / ".runtime" / "checks" / "spec-001"


async def test_failing_checks_summarize_only_the_end_of_the_output_and_point_to_the_log(tmp_path: Path) -> None:
    command = "for i in $(seq 1 500); do echo line-$i; done; echo final-error >&2; exit 3"
    r = await ChecksRunner(tmp_path).run(Checks(command), tmp_path, "SPEC-001", "integration-T-01")
    assert not r.ok and r.code == 3
    assert "final-error" in r.final and "line-1\n" not in r.final and len(r.final) <= FINAL_LIMIT
    assert "code 3" in r.summary() and str(r.log) in r.summary()


async def test_checks_that_time_out_kill_the_process_group(tmp_path: Path) -> None:
    """`sleep 30 & sleep 30`: if only the shell died, the background child would hold the output for 30 s."""
    start = time.monotonic()
    r = await ChecksRunner(tmp_path).run(Checks("sleep 30 & sleep 30", timeout_s=1), tmp_path, "SPEC-001", "merge")
    assert not r.ok and r.code is None and time.monotonic() - start < 10
    assert "timed out after 1 s" in r.summary()


async def test_checks_announce_when_they_start_and_when_they_end(tmp_path: Path) -> None:
    bus, running_checks = EventBus(), RunningChecks()
    kinds: list[str] = []
    bus.listen(lambda ev: kinds.append(ev.kind))
    bus.listen(running_checks.listen)
    checks = ChecksRunner(tmp_path, bus)
    running = asyncio.create_task(checks.run(Checks("sleep 0.5"), tmp_path, "SPEC-001", "integration-T-01", "T-01"))
    await asyncio.sleep(0.2)
    assert running_checks.now() == {("SPEC-001", "T-01"): "integration-T-01"}
    await running
    assert kinds == ["checks_started", "checks"] and running_checks.now() == {}


async def test_checks_that_crash_still_announce_the_end(tmp_path: Path) -> None:
    """Without the end event, the board would show the checks running until serve restarts."""
    bus, running_checks = EventBus(), RunningChecks()
    ends: list[dict[str, object]] = []
    bus.listen(running_checks.listen)
    kinds: list[str] = []
    bus.listen(lambda ev: kinds.append(ev.kind))
    bus.listen(lambda ev: ends.append(ev.data) if ev.kind == "checks_aborted" else None)
    checks = ChecksRunner(tmp_path, bus)
    with pytest.raises(FileNotFoundError):
        await checks.run(Checks("echo hi"), tmp_path / "does-not-exist", "SPEC-001", "integration-T-01", "T-01")
    assert running_checks.now() == {}
    # "checks_aborted", not "checks" with ok=False: it does not count as a failure for notices or knowledge history
    assert kinds == ["checks_started", "checks_aborted"] and "FileNotFoundError" in str(ends[0]["error"])


async def test_cancelled_checks_kill_the_process(tmp_path: Path) -> None:
    """Serve stopping cancels the checks: the process must not keep running orphaned in the worktree."""
    marker = tmp_path / "finished"
    checks = ChecksRunner(tmp_path, EventBus())
    running = asyncio.create_task(
        checks.run(Checks(f"sleep 1 && touch {marker}"), tmp_path, "SPEC-001", "integration-T-01", "T-01")
    )
    await asyncio.sleep(0.3)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    await asyncio.sleep(1.2)
    assert not marker.exists()
