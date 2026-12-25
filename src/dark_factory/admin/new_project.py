"""A request for something that does not exist yet: creates the repository (local, GitHub or Azure DevOps) before the
factory."""

from __future__ import annotations

import subprocess
from pathlib import Path

PROJECT_HOSTS = ("local", "github", "azure")
GITIGNORE = """# dependencies and builds
.venv/
node_modules/
dist/
build/
target/
__pycache__/
*.pyc

# environment and editors
.env*
.DS_Store
.idea/
.vscode/
"""


class InvalidProject(ValueError):
    pass


def _git(folder: Path, *args: str) -> str:
    output = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    if output.returncode != 0:
        raise InvalidProject(f"git {' '.join(args)}: {output.stderr.strip() or output.stdout.strip()}")
    return output.stdout.strip()


def _run_cmd(*args: str, cwd: Path) -> str:
    output = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=False)
    if output.returncode != 0:
        raise InvalidProject(f"{args[0]} {args[1]}: {output.stderr.strip() or output.stdout.strip()}")
    return output.stdout.strip()


def start_local(name: str, folder: Path) -> Path:
    """A git repository with a README, the .gitignore and an initial commit on main."""
    if folder.exists() and any(folder.iterdir()):
        raise InvalidProject(f"{folder} already exists and is not empty")
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q", "-b", "main")
    (folder / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (folder / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    _git(folder, "add", ".")
    _git(folder, "commit", "-q", "-m", "chore: initialize the repository")
    return folder


def publish(folder: Path, name: str, host: str, azure: str | None = None) -> str:
    """Creates the remote repository and pushes main; returns the URL the factory clones. `azure` = 'org/project'."""
    if host == "github":
        _run_cmd("gh", "repo", "create", name, "--private", "--source", str(folder), "--push", cwd=folder)
        return _git(folder, "remote", "get-url", "origin")
    if host == "azure":
        if not azure or "/" not in azure:
            raise InvalidProject("for Azure DevOps, pass --azure org/project")
        org, project = azure.split("/", 1)
        url = _run_cmd(
            "az",
            "repos",
            "create",
            "--name",
            name,
            "--project",
            project,
            "--org",
            f"https://dev.azure.com/{org}",
            "--query",
            "remoteUrl",
            "-o",
            "tsv",
            cwd=folder,
        )
        _git(folder, "remote", "add", "origin", url)
        _git(folder, "push", "-q", "-u", "origin", "main")
        return url
    return str(folder)


def create_repository(name: str, folder: Path, host: str = "local", azure: str | None = None) -> str:
    if host not in PROJECT_HOSTS:
        raise InvalidProject(f"invalid host '{host}' (use {', '.join(PROJECT_HOSTS)})")
    return publish(start_local(name, folder), name, host, azure)
