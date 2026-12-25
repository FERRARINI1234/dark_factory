"""Git helpers to set up and inspect repositories in tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

IDENTITY = ("-c", "user.name=dev", "-c", "user.email=dev@example.invalid")
"""Fixed author of the commits made by tests (does not depend on the machine's git config)."""


def git(folder: Path, *args: str) -> str:
    """Run `git args` in `folder` and return the output; fail the test if git fails."""
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout


def commit_everything(folder: Path, message: str = "wip") -> None:
    """`git add -A` followed by a commit with the test identity."""
    git(folder, "add", "-A")
    git(folder, *IDENTITY, "commit", "-q", "-m", message)


def commit_all(folder: Path, file: str, content: str, message: str = "wip") -> None:
    """Write `file` in `folder` and commit everything that changed."""
    (folder / file).write_text(content)
    commit_everything(folder, message)


def external_commit(remote: Path, clone: Path, file: str, content: str = "x = 1\n") -> None:
    """Someone outside the factory clones `remote` into `clone`, commits `file` and pushes to main.

    The commit message is `external: <file>`, so tests can recognize the commit in the log.
    """
    git(remote.parent, "clone", "-q", str(remote), str(clone))
    commit_all(clone, file, content, f"external: {file}")
    git(clone, "push", "-q", "origin", "main")


def log_main(repo: Path) -> list[str]:
    """Subjects of the commits on `repo`'s main, newest first."""
    return git(repo, "log", "--format=%s", "main").splitlines()


def file_on_main(repo: Path, path: str) -> str:
    """Content of `path` on `repo`'s main."""
    return git(repo, "show", f"main:{path}")


def work_folder(start_task_answer: str) -> Path:
    """Extract the worktree from the `start_task` answer ("... Work in: <folder> (branch ...)")."""
    return Path(start_task_answer.split("Work in: ")[1].split(" (branch")[0])
