"""First run: detects what can be detected and creates a factory ready to take requests.

`detect` creates nothing: it returns what an assistant (Claude Code or Cursor, through `/df-start`) needs to talk with
the user. `Plan` gathers the answers; `run` creates the factory from it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dark_factory.admin.factories import create_factory
from dark_factory.admin.service import AdminService
from dark_factory.admin.team_templates import list_teams
from dark_factory.domain.models import Checks
from dark_factory.providers.isolation import IsolationLevel, check_sandbox_available
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.pricing import suggested_models

CHECKS_BY_FILE = (
    ("pyproject.toml", ("uv run pytest -q", "pytest -q")),
    ("package.json", ("npm test", "pnpm test")),
    ("go.mod", ("go test ./...",)),
    ("Cargo.toml", ("cargo test",)),
    ("Makefile", ("make test",)),
)
CLIS = (
    ("claude", ("claude", "--version")),
    ("cursor", ("agent", "--version")),
    ("opencode", ("opencode", "--version")),
    ("antigravity", ("agy", "--version")),
    ("gh", ("gh", "--version")),
)
DEFAULT_BUDGET = 20.0
DEFAULT_TEAM = "feature"
SAMPLE_REQUEST = (
    "Sample: explain in the README how to run the tests",
    "Add a short section to the README that explains how to install the dependencies and run the tests. "
    "This is a sample request to watch the factory work end to end.",
)


@dataclass(frozen=True, slots=True)
class Plan:
    repo: str
    name: str
    folder: Path
    team: str = DEFAULT_TEAM
    checks: str | None = None
    budget: float | None = DEFAULT_BUDGET
    isolation: str = IsolationLevel.RULES.value
    language: str = "en"
    branch: str = "main"
    connect: str = "none"
    sample_request: bool = False


def root_files(repo: str) -> list[str]:
    """Names at the root of the target repository, when it is local (a plain folder, a clone or a bare repository)."""
    folder = Path(repo).expanduser()
    if not folder.is_dir():
        return []
    output = subprocess.run(
        ["git", "-C", str(folder), "ls-tree", "--name-only", "HEAD"], capture_output=True, text=True, check=False
    )
    return output.stdout.split() if output.returncode == 0 else sorted(a.name for a in folder.iterdir())


def checks_for(files: list[str]) -> list[str]:
    """Test commands suggested by the root files; the first one is the recommended one."""
    return [g for file, checks in CHECKS_BY_FILE if file in files for g in checks]


def repo_name(repo: str) -> str:
    base = repo.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git")
    return base or "factory"


def default_folder(name: str) -> Path:
    return Path.home() / "factories" / (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "factory")


def cli_version(args: tuple[str, ...]) -> str | None:
    if not shutil.which(args[0]):
        return None
    try:
        output = subprocess.run(list(args), capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return output.splitlines()[0] if output else args[0]


def connect_default(clis: dict[str, str | None]) -> str:
    return "claude" if clis.get("claude") else "cursor" if clis.get("cursor") else "none"


def system_language() -> str:
    """Language code from the system locale (`pt_BR.UTF-8` -> `pt-BR`); English when there is none."""
    raw = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    lang, _, region = raw.split(".")[0].partition("_")
    if not lang or lang in ("C", "POSIX", "en"):
        return "en"
    return f"{lang}-{region}" if region else lang


def detect(repo: str | None) -> dict[str, Any]:
    """Everything the assistant needs for the conversation, without creating anything."""
    target = repo or (str(Path.cwd()) if (Path.cwd() / ".git").exists() else None)
    checks = checks_for(root_files(target)) if target else []
    clis = {name: cli_version(args) for name, args in CLIS}
    name = repo_name(target) if target else None
    return {
        "repo": target,
        "checks": checks,
        "clis": clis,
        "team_templates": [{"name": m.name, "description": m.description} for m in list_teams()],
        "llm_models": suggested_models(),
        "sandbox": check_sandbox_available() or "available",
        "isolation_levels": [n.value for n in IsolationLevel],
        "factories": [{"root": str(r), "exists": (r / "FACTORY.md").exists()} for r in registry.load().factories],
        "defaults": {
            "name": name,
            "folder": str(default_folder(name)) if name else None,
            "team": DEFAULT_TEAM,
            "checks": checks[0] if checks else None,
            "budget": DEFAULT_BUDGET,
            "isolation": IsolationLevel.RULES.value,
            "language": system_language(),
            "connect": connect_default(clis),
        },
    }


async def run(plan: Plan) -> FactoryStore:
    """Creates the factory from the plan. Without checks and with a remote target, detects them in the fresh clone."""
    store = await create_factory(
        plan.folder, plan.name, plan.repo, plan.branch, (), plan.budget, plan.checks, plan.team, plan.language
    )
    f = store.load_factory()
    checks = plan.checks or next(iter(checks_for(root_files(str(store.root / "repo")))), None)
    changes: dict[str, Any] = {}
    if checks and f.checks is None:
        changes["checks"] = Checks(checks)
    if plan.isolation != f.isolation:
        changes["isolation"] = plan.isolation
    if changes:
        store.save_factory(replace(f, **changes))
        store.commit("quickstart: checks and isolation")
    if plan.sample_request:
        AdminService(store).submit_request(*SAMPLE_REQUEST, source="quickstart")
    return store
