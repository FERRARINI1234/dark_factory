from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

EXCLUDES = (".cursor/", ".dark_factory/")


class GitError(RuntimeError):
    pass


async def git(cwd: Path, *args: str, check: bool = True) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {err.decode().strip() or out.decode().strip()}")
    return out.decode()


async def git_ok(cwd: Path, *args: str) -> bool:
    """Run git and only tell whether it succeeded (for questions like merge-base --is-ancestor)."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )
    return await proc.wait() == 0


@dataclass(frozen=True, slots=True)
class Worktrees:
    """The factory's target repository: a bare clone in repo/ and checkouts in worktrees/<name>/<spec>/.

    Each agent has its own folder (`worktrees/<name>/`), where its session runs: the other agents' worktrees
    are out of its reach (see isolation)."""

    factory_root: Path

    @property
    def repo(self) -> Path:
        return self.factory_root / "repo"

    def folder(self, spec_id: str, name: str) -> Path:
        return self.agent_folder(name) / spec_id.lower()

    def agent_folder(self, name: str) -> Path:
        return self.factory_root / "worktrees" / name

    async def migrate_layout(self) -> int:
        """Old factories used worktrees/<spec>/<name>/: move each worktree to worktrees/<name>/<spec>/."""
        base = self.factory_root / "worktrees"
        moved = 0
        for old in sorted(base.glob("spec-*")) if base.exists() else []:
            for wt in sorted(p for p in old.iterdir() if p.is_dir()):
                destination = self.folder(old.name, wt.name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                await git(self.repo, "worktree", "move", str(wt), str(destination))
                moved += 1
            if not any(old.iterdir()):
                old.rmdir()
        return moved

    @staticmethod
    def branch(spec_id: str, name: str) -> str:
        return f"factory/{spec_id.lower()}/{name}"

    async def clone(self, url: str) -> None:
        if self.repo.exists():
            return
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        await git(self.repo.parent, "clone", "--bare", "-q", url, str(self.repo))
        info = self.repo / "info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_text("\n".join(EXCLUDES) + "\n", encoding="utf-8")

    async def update_base(self, base_branch: str) -> None:
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{base_branch}:refs/heads/{base_branch}")

    async def _branch_exists(self, branch: str) -> bool:
        output = await git(self.repo, "branch", "--list", branch)
        return bool(output.strip())

    async def prepare_integration(self, spec_id: str, base_branch: str) -> Path:
        destination = self.folder(spec_id, "integration")
        if destination.exists():
            return destination
        branch = self.branch(spec_id, "integration")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if await self._branch_exists(branch):
            await git(self.repo, "worktree", "add", "-q", str(destination), branch)
        else:
            await git(self.repo, "worktree", "add", "-q", "-b", branch, str(destination), base_branch)
        return destination

    async def prepare_executor(self, spec_id: str, name: str) -> Path:
        """(Re)create the executor's branch from the current integration. Called at the start of each task."""
        destination = self.folder(spec_id, name)
        integration = self.branch(spec_id, "integration")
        branch = self.branch(spec_id, name)
        if destination.exists():
            await git(destination, "reset", "-q", "--hard")
            await git(destination, "clean", "-qfd")
            await git(destination, "checkout", "-q", "-B", branch, integration)
            return destination
        destination.parent.mkdir(parents=True, exist_ok=True)
        await git(self.repo, "worktree", "add", "-q", "-B", branch, str(destination), integration)
        return destination

    async def remove_spec(self, spec_id: str) -> None:
        for folder in sorted((self.factory_root / "worktrees").glob(f"*/{spec_id.lower()}")):
            await git(self.repo, "worktree", "remove", "--force", str(folder), check=False)
        await git(self.repo, "worktree", "prune")
        prefix = f"factory/{spec_id.lower()}/"
        output = await git(self.repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}")
        for branch in output.split():
            await git(self.repo, "branch", "-D", branch)
        refs = await git(
            self.repo, "for-each-ref", "--format=%(refname)", f"refs/dark-factory/integrated/{spec_id.lower()}/"
        )
        for ref in refs.split():
            await git(self.repo, "update-ref", "-d", ref)

    @staticmethod
    def _integrated_ref(spec_id: str, name: str) -> str:
        return f"refs/dark-factory/integrated/{spec_id.lower()}/{name}"

    async def mark_integrated(self, spec_id: str, name: str) -> None:
        """Record how far the executor's branch has been integrated (the squash leaves no trace in the integration)."""
        await git(
            self.repo, "update-ref", self._integrated_ref(spec_id, name), f"refs/heads/{self.branch(spec_id, name)}"
        )

    async def pending_work(self, spec_id: str, name: str) -> list[str]:
        """What is in the executor's worktree that has not entered the integration yet: files and commits."""
        folder = self.folder(spec_id, name)
        if not folder.exists():
            return []
        items = [f"uncommitted: {line[3:]}" for line in (await git(folder, "status", "--porcelain")).splitlines()]
        exclude = [self.branch(spec_id, "integration")]
        ref = self._integrated_ref(spec_id, name)
        if await git_ok(self.repo, "rev-parse", "--verify", "-q", ref):
            exclude.append(ref)
        commits = (await git(folder, "log", "--format=%h %s", "HEAD", "--not", *exclude)).splitlines()
        if commits:
            names = await git(folder, "log", "--format=", "--name-only", "HEAD", "--not", *exclude)
            files = sorted({n for n in names.splitlines() if n})
            items += [f"commit {c}" for c in commits] + [f"files in those commits: {', '.join(files)}"]
        return items

    async def publish(self, spec_id: str) -> str:
        """Push the integration. Forced: the branch belongs to the factory and is rebased onto the base before the PR
        and the merge."""
        branch = self.branch(spec_id, "integration")
        await git(self.repo, "push", "-q", "--force", "origin", f"{branch}:{branch}")
        return branch

    async def base_moved(self, spec_id: str, base_branch: str) -> bool:
        """True when the local (already updated) base is not an ancestor of the spec integration."""
        integration = self.branch(spec_id, "integration")
        return not await git_ok(self.repo, "merge-base", "--is-ancestor", base_branch, integration)

    async def rebase_in_progress(self, spec_id: str) -> bool:
        folder = self.folder(spec_id, "integration")
        if not folder.exists():
            return False
        for marker in ("rebase-merge", "rebase-apply"):
            path = (await git(folder, "rev-parse", "--git-path", marker)).strip()
            if (folder / path).exists():
                return True
        return False
