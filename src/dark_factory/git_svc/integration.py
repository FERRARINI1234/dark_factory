from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from dark_factory.git_svc.worktrees import GitError, Worktrees, git, git_ok
from dark_factory.quality.checks import ChecksResult

Checker = Callable[[Path], Awaitable["ChecksResult | None"]]


@dataclass(frozen=True, slots=True)
class IntegrationResult:
    commit: str | None
    conflicts: tuple[str, ...] = ()
    checks: ChecksResult | None = None

    @property
    def checks_failed(self) -> bool:
        return self.checks is not None and not self.checks.ok

    @property
    def ok(self) -> bool:
        return self.commit is not None


@dataclass(frozen=True, slots=True)
class SyncResult:
    conflicts: tuple[str, ...] = ()
    head: str | None = None
    rewrote: bool = False
    """The rebase replaced the spec's commits (the base had moved): the old SHAs no longer exist."""

    @property
    def ok(self) -> bool:
        return not self.conflicts


@dataclass(frozen=True, slots=True)
class CommitInfo:
    """A commit as the history keeps it: enough to show it after the worktrees and branches are gone."""

    sha: str
    task: str | None
    message: str
    author: str
    added: int
    removed: int
    files: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {**asdict(self), "files": list(self.files)}


SEPARATOR = "\x1e"
FIELD = "\x1f"
FORMAT = f"{SEPARATOR}%H{FIELD}%an{FIELD}%s{FIELD}%(trailers:key=Factory-Task,valueonly,separator=%x2C)"
UNQUOTED = ("-c", "core.quotePath=false")
"""Paths with non-ASCII characters come out as they are, not quoted in octal."""


def read_log(output: str) -> list[CommitInfo]:
    """Parse `git log --numstat --format=FORMAT`: a header per commit and, below it, `+ - file` per file."""
    commits = []
    for block in output.split(SEPARATOR)[1:]:
        header, _, numstat = block.partition("\n")
        sha, author, message, task = (header.split(FIELD) + [""] * 4)[:4]
        added = removed = 0
        files = []
        for line in numstat.splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            added += int(parts[0]) if parts[0].isdigit() else 0  # binary files come as "-"
            removed += int(parts[1]) if parts[1].isdigit() else 0
            files.append(parts[2])
        first = task.split(",")[0].strip()  # a commit with more than one Factory-Task: the first one wins
        commits.append(CommitInfo(sha, first or None, message, author, added, removed, tuple(files)))
    return commits


@dataclass(frozen=True, slots=True)
class Author:
    name: str
    email: str


class Integration:
    """Applies the 1 task = 1 commit rule: squashes the executor's branch into the spec integration."""

    def __init__(self, worktrees: Worktrees) -> None:
        self.worktrees = worktrees
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._lock_base = asyncio.Lock()

    async def update_base(self, base_branch: str) -> None:
        """Fetch the base into the bare clone, one at a time (concurrent fetches fight over the ref lock)."""
        async with self._lock_base:
            await self.worktrees.update_base(base_branch)

    async def prepare_executor(self, spec_id: str, base_branch: str, name: str, keep: bool) -> Path:
        """The spec integration (branched from the current base) and the executor's worktree, under the spec lock.
        With `keep`, an existing worktree stays as it is (returned or resumed task)."""
        async with self._locks[spec_id]:
            if not self.worktrees.folder(spec_id, "integration").exists():
                await self.update_base(base_branch)
            await self.worktrees.prepare_integration(spec_id, base_branch)
            folder = self.worktrees.folder(spec_id, name)
            if keep and folder.exists():
                return folder
            return await self.worktrees.prepare_executor(spec_id, name)

    async def integrate_task(
        self,
        spec_id: str,
        task_id: str,
        title: str,
        executor: str,
        author: Author,
        check: Checker | None = None,
    ) -> IntegrationResult:
        async with self._locks[spec_id]:
            folder = self.worktrees.folder(spec_id, "integration")
            if await self.worktrees.rebase_in_progress(spec_id):
                raise GitError("the spec is syncing with the base; wait for the sync to finish")
            if await self._conflicts(spec_id):
                raise GitError("this spec has an open integration with a conflict; finish it first")
            await self._clean(folder)
            branch = self.worktrees.branch(spec_id, executor)
            await git(folder, *await self._identity(folder), "merge", "--squash", branch, check=False)
            conflicts = await self._conflicts(spec_id)
            if conflicts:
                await self.worktrees.mark_integrated(spec_id, executor)
                return IntegrationResult(commit=None, conflicts=conflicts)
            r = await self._check_commit(spec_id, task_id, title, author, check)
            if r.commit:
                await self.worktrees.mark_integrated(spec_id, executor)
            return r

    async def pending_work(self, spec_id: str, name: str) -> list[str]:
        async with self._locks[spec_id]:
            return await self.worktrees.pending_work(spec_id, name)

    async def finish_integration(
        self, spec_id: str, task_id: str, title: str, author: Author, check: Checker | None = None
    ) -> IntegrationResult:
        async with self._locks[spec_id]:
            pending_ones = await self._conflicts(spec_id)
            if pending_ones:
                return IntegrationResult(commit=None, conflicts=pending_ones)
            return await self._check_commit(spec_id, task_id, title, author, check)

    async def _check_commit(
        self, spec_id: str, task_id: str, title: str, author: Author, check: Checker | None
    ) -> IntegrationResult:
        """Checks between the squash and the commit: on failure, undo the squash and nothing enters the integration."""
        folder = self.worktrees.folder(spec_id, "integration")
        await git(folder, "add", "-A")
        if not (await git(folder, "diff", "--cached", "--name-only")).strip():
            raise GitError(f"{task_id}: no changes to integrate")
        checks = await check(folder) if check else None
        if checks is not None and not checks.ok:
            await self._clean(folder)
            return IntegrationResult(commit=None, checks=checks)
        commit = await self._commit(spec_id, task_id, title, author)
        await git(folder, "clean", "-qfd")  # checks artifacts (test caches etc.) do not carry over to the next one
        return IntegrationResult(commit=commit, checks=checks)

    @staticmethod
    async def _clean(folder: Path) -> None:
        await git(folder, "reset", "-q", "--hard", "HEAD")
        await git(folder, "clean", "-qfd")

    async def sync_with_base(self, spec_id: str, base_branch: str) -> SyncResult:
        """Rebase the integration onto the (already updated) base. On conflict, the rebase stops to be resolved."""
        async with self._locks[spec_id]:
            folder = self.worktrees.folder(spec_id, "integration")
            if await self.worktrees.rebase_in_progress(spec_id):
                return replace(await self._sync_state(spec_id), rewrote=True)
            before = (await git(folder, "rev-parse", "HEAD")).strip()
            await self._clean(folder)
            await git(folder, *await self._identity(folder), "rebase", "-q", base_branch, check=False)
            r = await self._sync_state(spec_id)
            return replace(r, rewrote=r.head != before)

    async def continue_sync(self, spec_id: str) -> SyncResult:
        """After the conflicts are resolved and added (git add), continue the rebase."""
        async with self._locks[spec_id]:
            folder = self.worktrees.folder(spec_id, "integration")
            pending_ones = await self._conflicts(spec_id)
            if pending_ones or not await self.worktrees.rebase_in_progress(spec_id):
                return await self._sync_state(spec_id)
            identity = await self._identity(folder)
            await git(folder, *identity, "-c", "core.editor=true", "rebase", "--continue", check=False)
            return await self._sync_state(spec_id)

    async def _sync_state(self, spec_id: str) -> SyncResult:
        folder = self.worktrees.folder(spec_id, "integration")
        conflicts = await self._conflicts(spec_id)
        if not conflicts and await self.worktrees.rebase_in_progress(spec_id):
            raise GitError("the rebase stopped without a file conflict; see git status in the integration worktree")
        head = None if conflicts else (await git(folder, "rev-parse", "HEAD")).strip()
        return SyncResult(conflicts, head)

    @staticmethod
    async def _identity(folder: Path) -> list[str]:
        if (await git(folder, "config", "user.name", check=False)).strip():
            return []
        return ["-c", "user.name=dark_factory", "-c", "user.email=dark_factory@localhost"]

    async def discard_integration(self, spec_id: str) -> None:
        async with self._locks[spec_id]:
            folder = self.worktrees.folder(spec_id, "integration")
            await git(folder, "reset", "-q", "--hard", "HEAD")
            await git(folder, "clean", "-qfd")

    async def spec_commits(self, spec_id: str, base_branch: str) -> list[str]:
        folder = self.worktrees.folder(spec_id, "integration")
        output = await git(folder, "log", "--format=%s", f"{base_branch}..HEAD")
        return output.splitlines()

    async def _conflicts(self, spec_id: str) -> tuple[str, ...]:
        folder = self.worktrees.folder(spec_id, "integration")
        output = await git(folder, "diff", "--name-only", "--diff-filter=U")
        return tuple(output.split())

    async def _commit(self, spec_id: str, task_id: str, title: str, author: Author) -> str:
        """Commit what is already in the index (the checks may have created files that must not go in)."""
        folder = self.worktrees.folder(spec_id, "integration")
        identity = await self._identity(folder)
        message = f"{task_id}: {title}\n\nFactory-Task: {task_id}\nFactory-Spec: {spec_id.upper()}"
        await git(folder, *identity, "commit", "-q", f"--author={author.name} <{author.email}>", "-m", message)
        return (await git(folder, "rev-parse", "HEAD")).strip()

    async def task_diff(self, spec_id: str, name: str, limit: int = 60_000) -> str:
        """What the executor's branch adds to the integration (stat and patch, cut at `limit` characters): the
        reviewer's view, through the factory instead of git in a shell, which the sandbox may not allow."""
        async with self._locks[spec_id]:
            folder = self.worktrees.folder(spec_id, "integration")
            span = f"{self.worktrees.branch(spec_id, 'integration')}...{self.worktrees.branch(spec_id, name)}"
            stat = (await git(folder, "diff", "--stat", span)).strip()
            if not stat:
                return ""
            patch = await git(folder, *UNQUOTED, "diff", span)
        cut = f"\n[cut at {limit} characters]" if len(patch) > limit else ""
        return f"{stat}\n\n{patch[:limit]}{cut}"

    # ---------- history: what to record on the timeline while git still has it ----------
    async def describe(self, spec_id: str, sha: str) -> CommitInfo:
        folder = self.worktrees.folder(spec_id, "integration")
        return read_log(await git(folder, *UNQUOTED, "show", "--no-renames", "--numstat", f"--format={FORMAT}", sha))[0]

    async def registered_items(self, spec_id: str) -> list[CommitInfo]:
        """The spec's commits in the integration, oldest first, found by the `Factory-Spec` trailer: this does not
        depend on where the base is (after the merge, `base..HEAD` would be empty)."""
        folder = self.worktrees.folder(spec_id, "integration")
        filter_by = f"^Factory-Spec: {spec_id.upper()}$"
        output = await git(
            folder,
            *UNQUOTED,
            "log",
            "--reverse",
            "--no-renames",
            "--numstat",
            f"--format={FORMAT}",
            "--grep",
            filter_by,
        )
        return read_log(output)

    async def base_merge(self, spec_id: str, base_branch: str) -> str | None:
        """The base commit that brought in the spec: the first merge commit containing the integration HEAD or,
        without a merge commit (fast-forward), the HEAD itself. None if the base does not contain the spec yet."""
        folder = self.worktrees.folder(spec_id, "integration")
        head = (await git(folder, "rev-parse", "HEAD")).strip()
        if not await git_ok(folder, "merge-base", "--is-ancestor", head, base_branch):
            return None
        merges = (
            await git(folder, "rev-list", "--topo-order", "--merges", "--ancestry-path", f"{head}..{base_branch}")
        ).split()
        return merges[-1] if merges else head

    async def attempt(self, spec_id: str, name: str) -> CommitInfo | None:
        """What the executor delivers when reporting done: the HEAD of their branch and the diff against the
        integration. None if there is no new commit (HEAD would be an already integrated commit) or if git fails:
        it is only a record."""
        folder = self.worktrees.folder(spec_id, name)
        integration = self.worktrees.branch(spec_id, "integration")
        try:
            if not folder.exists() or not int(
                (await git(folder, "rev-list", "--count", f"{integration}..HEAD")).strip()
            ):
                return None
            header = await git(folder, *UNQUOTED, "log", "-1", f"--format={FORMAT}", "HEAD")
            numstat = await git(folder, *UNQUOTED, "diff", "--no-renames", "--numstat", f"{integration}...HEAD")
        except (GitError, OSError, ValueError):
            return None
        return read_log(header.rstrip("\n") + "\n" + numstat)[0]
