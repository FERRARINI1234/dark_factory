from __future__ import annotations

import secrets
import shutil
from dataclasses import replace
from importlib import resources
from pathlib import Path

from dark_factory.admin.service import AdminService
from dark_factory.admin.team_templates import apply_team, load_team_template
from dark_factory.domain.models import Checks, Factory, Provider, RoleCatalog
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore
from dark_factory.store.frontmatter_io import read_md
from dark_factory.store.migration import open_factory

SUPERVISOR_MODEL = "claude-opus-5-6"
REVIEWER_MODEL = "claude-sonnet-5-6"


def admin_token_path() -> Path:
    return registry.home() / "admin.token"


def token_admin(new_one: bool = False) -> str:
    """Token of the admin MCP, stored with mode 0600 in DARK_FACTORY_HOME."""
    file = admin_token_path()
    if file.exists() and not new_one:
        return file.read_text(encoding="utf-8").strip()
    file.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    file.write_text(token, encoding="utf-8")
    file.chmod(0o600)
    return token


def _copy_role_templates(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    folder = resources.files("dark_factory.admin").joinpath("roles")
    for name in ("supervisor.md", "reviewer.md"):
        target = destination / name
        if not target.exists():
            with resources.as_file(folder.joinpath(name)) as source:
                shutil.copyfile(source, target)


async def create_factory(
    root: Path,
    name: str,
    target_repo: str,
    base_branch: str = "main",
    catalogs: tuple[RoleCatalog, ...] = (),
    budget_usd: float | None = None,
    checks: str | None = None,
    model: str | None = None,
    language: str = "en",
) -> FactoryStore:
    """File structure + its own git, a bare clone of the target and the team: the one from a team template (feature,
    bugfix, refactor) or, without a template, just the Supervisor and the PR Reviewer."""
    if model:
        load_team_template(model)
    root = root.expanduser().resolve()
    if (root / "FACTORY.md").exists():
        raise FileExistsError(f"a factory already exists at {root}")
    store = FactoryStore.create(
        Factory(
            root=root,
            name=name,
            target_repo=target_repo,
            base_branch=base_branch,
            role_catalogs=catalogs,
            budget_usd=budget_usd,
            language=language,
        )
    )
    _copy_role_templates(root / "roles")
    if model:
        apply_team(store, model)
    else:
        _minimal_team(store)
    if checks:
        store.save_factory(replace(store.load_factory(), checks=Checks(checks)))
        store.commit("factory: checks")
    await Worktrees(root).clone(target_repo)
    registry.register_factory(root)
    return store


def _minimal_team(store: FactoryStore) -> None:
    admin = AdminService(store)
    supervisor = admin.hire_agent(
        name="Supervisor",
        title="Factory supervisor",
        provider=Provider.CLAUDE.value,
        model=SUPERVISOR_MODEL,
        role="supervisor",
        can_hire=True,
        max_reports=8,
        about="I coordinate the factory: I turn requests into specs, build the team and make sure it delivers.",
    )
    reviewer = admin.hire_agent(
        name="Reviewer",
        title="PR reviewer",
        provider=Provider.CLAUDE.value,
        model=REVIEWER_MODEL,
        role="reviewer",
        manager=supervisor.uuid,
        about="I review the whole spec's PR before the merge, with clear criteria and no personal taste.",
    )
    store.save_factory(
        replace(
            store.load_factory(),
            supervisor=supervisor.uuid,
            reviewer=reviewer.uuid,
        )
    )
    store.commit("factory: Supervisor and PR reviewer")


def factory_root(reference: str | None) -> Path:
    """Folder of a factory by path, by registered name, or the only one registered. Opens nothing."""
    if reference and (Path(reference).expanduser() / "FACTORY.md").exists():
        return Path(reference).expanduser().resolve()
    registered = [p for p in registry.load().factories if (p / "FACTORY.md").exists()]
    if reference:
        for root in registered:
            meta = read_md(root / "FACTORY.md")[0]
            if str(meta.get("name") or meta.get("nome") or "").lower() == reference.lower():
                return root
        raise LookupError(f"factory '{reference}' not found")
    if len(registered) == 1:
        return registered[0]
    raise LookupError("pass --factory (no factory or several factories are registered)")


def resolve_factory(reference: str | None) -> FactoryStore:
    """The factory by path, by registered name, or the only one registered (migrated when still in the old format)."""
    return open_factory(factory_root(reference))
