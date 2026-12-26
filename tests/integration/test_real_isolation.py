"""Real isolation: checks in the system sandbox, the per-agent worktree layout, and `serve` refusing to start
without a sandbox."""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory import cli
from dark_factory.domain.models import Checks, Provider
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.isolation import IsolationLevel, boundary, bwrap_arguments, check_sandbox_available
from dark_factory.quality.checks import ChecksRunner
from dark_factory.store.factory_store import FactoryStore

no_sandbox = check_sandbox_available()


@pytest.mark.skipif(not os.environ.get("CI"), reason="CI only, where the sandbox is installed")
def test_sandbox_is_available_on_ci() -> None:
    """Without this, the real sandbox test would be skipped silently and a broken sandbox would pass."""
    assert no_sandbox is None


@pytest.mark.skipif(no_sandbox is not None, reason=f"system sandbox unavailable: {no_sandbox}")
async def test_sandboxed_checks_neither_read_secrets_nor_write_outside_the_worktree(tmp_path: Path) -> None:
    root = tmp_path / "fac"
    worktree = root / "worktrees" / "diego-1" / "spec-001"
    worktree.mkdir(parents=True)
    (root / ".runtime").mkdir()
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("SECRET")
    outside = tmp_path / "outside.txt"
    checks = ChecksRunner(root / ".runtime", isolation=lambda: (IsolationLevel.SANDBOX, (str(secret),)))

    async def run(command: str) -> bool:
        return (await checks.run(Checks(command=command, timeout_s=30), worktree, "SPEC-001", "test")).ok

    assert await run("echo ok > inside.txt") and (worktree / "inside.txt").exists()
    assert not await run(f"cat {secret / 'key'}")
    assert not await run(f"echo x > {outside}") and not outside.exists()
    assert not await run(f"ls {root / '.runtime'}/checks")


async def test_checks_at_rules_level_run_without_a_sandbox(tmp_path: Path) -> None:
    checks = ChecksRunner(tmp_path / ".runtime", isolation=lambda: (IsolationLevel.RULES, ()))
    r = await checks.run(Checks(command="echo ok > f.txt", timeout_s=30), tmp_path, "SPEC-001", "test")
    assert r.ok and (tmp_path / "f.txt").exists()


async def test_worktrees_live_in_the_agent_folder_and_the_old_layout_migrates(cloned_factory: FactoryStore) -> None:
    wt = Worktrees(cloned_factory.root)
    await wt.prepare_integration("SPEC-001", "main")
    executor = await wt.prepare_executor("SPEC-001", "diego-bbbbbbbb")
    assert executor == cloned_factory.root / "worktrees" / "diego-bbbbbbbb" / "spec-001"
    old = cloned_factory.root / "worktrees" / "spec-001" / "otto-cccccccc"
    old.parent.mkdir(parents=True)
    subprocess.run(["git", "-C", str(wt.repo), "worktree", "add", "-q", "-b", "x", str(old), "main"], check=True)
    assert await wt.migrate_layout() == 1
    assert (cloned_factory.root / "worktrees" / "otto-cccccccc" / "spec-001" / "app.py").exists()
    assert not (cloned_factory.root / "worktrees" / "spec-001").exists()
    await wt.remove_spec("SPEC-001")
    assert not list((cloned_factory.root / "worktrees").glob("*/spec-001"))


def test_serve_refuses_to_start_at_sandbox_level_without_the_system_sandbox(
    factory: FactoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory.save_factory(replace(factory.load_factory(), isolation="sandbox"))
    factory.commit("sandbox")
    monkeypatch.setattr(
        "dark_factory.providers.isolation.check_sandbox_available", lambda: "bubblewrap is not installed"
    )
    r = CliRunner().invoke(cli.app, ["serve", "-f", str(factory.root)])
    assert r.exit_code == 1 and "'sandbox' isolation is unavailable" in r.output and "bubblewrap" in r.output


@pytest.mark.skipif(no_sandbox is not None, reason=f"system sandbox unavailable: {no_sandbox}")
async def test_git_works_in_the_worktree_inside_the_sandbox(cloned_factory: FactoryStore, tmp_path: Path) -> None:
    """A worktree keeps its objects, refs and index in the shared clone (repo/): without it, no agent can commit."""
    wt = Worktrees(cloned_factory.root)
    await wt.prepare_integration("SPEC-001", "main")
    work = await wt.prepare_executor("SPEC-001", "diego-bbbbbbbb")
    (cloned_factory.root / ".runtime").mkdir(exist_ok=True)
    temp = tmp_path / "tmp"
    temp.mkdir()
    jail = bwrap_arguments(boundary(IsolationLevel.SANDBOX, cloned_factory.root, work, temp))
    env = {**os.environ, "GIT_AUTHOR_NAME": "Diego", "GIT_AUTHOR_EMAIL": "d@x", "GIT_COMMITTER_NAME": "Diego"}
    env["GIT_COMMITTER_EMAIL"] = "d@x"

    def inside(command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([*jail, "sh", "-c", command], capture_output=True, text=True, env=env, check=False)

    done = inside("echo new > new.py && git add new.py && git commit -q -m 'T-01: new' && git status --short")
    assert done.returncode == 0, done.stderr
    assert (
        "T-01: new"
        in subprocess.run(
            ["git", "-C", str(work), "log", "-1", "--format=%s"], capture_output=True, text=True, check=True
        ).stdout
    )
    assert inside(f"ls {cloned_factory.root / '.runtime'} | wc -l").stdout.strip() == "0"
    assert inside(f"echo x > {cloned_factory.root / 'FACTORY.md'}").returncode != 0


@pytest.mark.skipif(no_sandbox is not None, reason=f"system sandbox unavailable: {no_sandbox}")
def test_the_integration_is_readable_by_all_and_writable_by_some(tmp_path: Path) -> None:
    root = tmp_path / "fac"
    spec = root / "worktrees" / "integration" / "spec-001"
    spec.mkdir(parents=True)
    (spec / "app.py").write_text("x = 1\n")
    me = root / "worktrees" / "diego-1"
    me.mkdir()
    temp = tmp_path / "tmp"
    temp.mkdir()

    def inside(writable: bool, command: str) -> subprocess.CompletedProcess[str]:
        limits = boundary(IsolationLevel.SANDBOX, root, me, temp, integration_writable=writable)
        return subprocess.run([*bwrap_arguments(limits), "sh", "-c", command], capture_output=True, text=True)

    assert inside(False, f"cat {spec / 'app.py'}").stdout == "x = 1\n"
    assert inside(False, f"echo y > {spec / 'app.py'}").returncode != 0
    assert inside(True, f"echo y > {spec / 'app.py'}").returncode == 0
    assert (spec / "app.py").read_text() == "y\n"


def test_serve_at_rules_level_needs_the_system_sandbox_for_an_antigravity_agent(
    factory: FactoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    gemini = next(p for p in factory.list_agents() if p.active and p.uuid != factory.load_factory().supervisor)
    factory.save_agent(replace(gemini, provider=Provider.ANTIGRAVITY, model="gemini-4-hydrogen-low"))
    factory.save_factory(replace(factory.load_factory(), isolation="rules"))
    factory.commit("antigravity at rules")
    monkeypatch.setattr(
        "dark_factory.providers.isolation.check_sandbox_available", lambda: "bubblewrap is not installed"
    )
    r = CliRunner().invoke(cli.app, ["serve", "-f", str(factory.root)])
    assert r.exit_code == 1 and "'sandbox' isolation is unavailable" in r.output
    assert f"needed by {gemini.name} (antigravity)" in r.output
