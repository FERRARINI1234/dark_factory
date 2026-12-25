"""Integration git: bare clone, per-agent worktrees, one commit per task, conflicts and publishing."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.git_svc.integration import Author, Integration
from dark_factory.git_svc.worktrees import GitError, Worktrees
from tests.support.git import commit_all, git

AUTHOR = Author("Sofia (dark_factory)", "sofia@dark-factory.local")


@pytest.fixture
async def wt(tmp_path: Path, remote_repo: Path) -> Worktrees:
    """Clone of the remote with the SPEC-001 integration worktree already prepared (no factory, no agents)."""
    w = Worktrees(tmp_path / "fac")
    await w.clone(str(remote_repo))
    await w.prepare_integration("SPEC-001", "main")
    return w


async def test_clone_is_bare_ignores_provider_folders_and_creates_the_integration_worktree(wt: Worktrees) -> None:
    assert (wt.repo / "HEAD").exists()
    assert ".cursor/" in (wt.repo / "info" / "exclude").read_text()
    assert (wt.folder("SPEC-001", "integration") / "app.py").exists()


async def test_task_becomes_a_single_commit_even_with_many_executor_commits(wt: Worktrees) -> None:
    diego = await wt.prepare_executor("SPEC-001", "diego")
    for i in range(4):
        commit_all(diego, f"m{i}.py", f"x={i}\n", f"wip {i}")
    integ = Integration(wt)
    r = await integ.integrate_task("SPEC-001", "T-01", "Agent parser", "diego", AUTHOR)
    assert r.ok and r.conflicts == ()
    assert await integ.spec_commits("SPEC-001", "main") == ["T-01: Agent parser"]
    author = git(wt.folder("SPEC-001", "integration"), "log", "-1", "--format=%an|%B")
    assert author.startswith("Sofia (dark_factory)|") and "Factory-Task: T-01" in author


async def test_new_executor_worktree_starts_from_what_was_already_integrated(wt: Worktrees) -> None:
    integ = Integration(wt)
    diego = await wt.prepare_executor("SPEC-001", "diego")
    commit_all(diego, "a.py", "a\n", "a")
    await integ.integrate_task("SPEC-001", "T-01", "A", "diego", AUTHOR)
    rafa = await wt.prepare_executor("SPEC-001", "rafa")
    assert (rafa / "a.py").exists()


async def test_conflict_blocks_new_integrations_until_resolved_and_finished(wt: Worktrees) -> None:
    integ = Integration(wt)
    diego = await wt.prepare_executor("SPEC-001", "diego")
    rafa = await wt.prepare_executor("SPEC-001", "rafa")
    commit_all(diego, "pyproject.toml", '[project]\nname = "target"\nversion = "0.2.0"\n', "bump diego")
    commit_all(rafa, "pyproject.toml", '[project]\nname = "target"\nversion = "0.1.1"\n', "bump rafa")
    assert (await integ.integrate_task("SPEC-001", "T-01", "Diego", "diego", AUTHOR)).ok

    r = await integ.integrate_task("SPEC-001", "T-02", "Rafa", "rafa", AUTHOR)
    assert not r.ok and r.conflicts == ("pyproject.toml",)

    with pytest.raises(GitError, match="open integration with a conflict"):
        await integ.integrate_task("SPEC-001", "T-03", "Other", "diego", AUTHOR)

    pending = await integ.finish_integration("SPEC-001", "T-02", "Rafa", AUTHOR)
    assert not pending.ok

    integration = wt.folder("SPEC-001", "integration")
    (integration / "pyproject.toml").write_text('[project]\nname = "target"\nversion = "0.3.0"\n')
    git(integration, "add", "pyproject.toml")
    final = await integ.finish_integration("SPEC-001", "T-02", "Rafa", AUTHOR)
    assert final.ok
    assert await integ.spec_commits("SPEC-001", "main") == ["T-02: Rafa", "T-01: Diego"]


async def test_task_without_changes_is_refused(wt: Worktrees) -> None:
    await wt.prepare_executor("SPEC-001", "diego")
    with pytest.raises(GitError, match="no changes"):
        await Integration(wt).integrate_task("SPEC-001", "T-01", "Empty", "diego", AUTHOR)


async def test_publish_pushes_the_branch_and_remove_spec_deletes_worktrees_and_branches(
    wt: Worktrees, remote_repo: Path
) -> None:
    diego = await wt.prepare_executor("SPEC-001", "diego")
    commit_all(diego, "a.py", "a\n", "a")
    await Integration(wt).integrate_task("SPEC-001", "T-01", "A", "diego", AUTHOR)
    branch = await wt.publish("SPEC-001")
    remote_branches = git(remote_repo, "branch", "--list")
    assert branch in remote_branches

    await wt.remove_spec("SPEC-001")
    assert not (wt.factory_root / "worktrees" / "spec-001").exists()
    local_branches = git(wt.repo, "branch", "--list", "factory/*")
    assert local_branches.strip() == ""
