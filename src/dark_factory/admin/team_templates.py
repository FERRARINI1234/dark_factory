"""Ready-made team templates (feature, bugfix, refactor): agents with a hierarchy and the factory's slots.

Each template is a YAML file in `admin/team_templates/` with a `factory` part (fields that override the factory's)
and the list of `agents`. An agent points to its manager by `key` and may fill a `slot` (supervisor, reviewer or qa).
The roles the template uses come from `admin/roles` (MIT) and are copied if the factory does not have them.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field, replace
from importlib import resources
from typing import Any

import yaml

from dark_factory.admin.service import AdminService, InvalidManagement
from dark_factory.domain.models import Agent, Provider
from dark_factory.store.factory_store import FactoryStore

SLOTS = ("supervisor", "reviewer", "qa")
FACTORY_FIELDS = frozenset({"max_parallel", "qa_command", "idle_max_hours", "isolation", "turn_timeout_s"})
AGENT_FIELDS = frozenset(
    {
        "name",
        "title",
        "provider",
        "model",
        "role",
        "can_hire",
        "max_reports",
        "about",
        "skills",
        "mcps",
        "context_window_max",
        "personality",
    }
)


@dataclass(frozen=True)
class TeamTemplate:
    name: str
    description: str
    factory: dict[str, Any] = field(default_factory=dict)
    agents: tuple[dict[str, Any], ...] = ()


def _folder() -> Any:
    return resources.files("dark_factory.admin").joinpath("team_templates")


def list_teams() -> list[TeamTemplate]:
    return [
        load_team_template(a.name.removesuffix(".yaml"))
        for a in sorted(_folder().iterdir(), key=lambda a: a.name)
        if a.name.endswith(".yaml")
    ]


def load_team_template(name: str) -> TeamTemplate:
    file = _folder().joinpath(f"{name}.yaml")
    if not file.is_file():
        available = ", ".join(m.removesuffix(".yaml") for m in sorted(a.name for a in _folder().iterdir()))
        raise InvalidManagement(f"team template '{name}' does not exist (available: {available})")
    raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    model = TeamTemplate(
        name, raw.get("description", ""), dict(raw.get("factory") or {}), tuple(raw.get("agents") or ())
    )
    _validate(model)
    return model


def _validate(model: TeamTemplate) -> None:
    keys: set[str] = set()
    for p in model.agents:
        if p.get("manager") and p["manager"] not in keys:
            raise InvalidManagement(f"{model.name}: manager '{p['manager']}' must come before '{p.get('key')}'")
        if p.get("slot") and p["slot"] not in SLOTS:
            raise InvalidManagement(f"{model.name}: invalid slot '{p['slot']}' (use {', '.join(SLOTS)})")
        keys.add(p["key"])
    if invalid := set(model.factory) - FACTORY_FIELDS:
        raise InvalidManagement(f"{model.name}: unsupported factory fields: {', '.join(sorted(invalid))}")


def _copy_role(store: FactoryStore, name: str) -> None:
    target = store.root / "roles" / f"{name}.md"
    source = resources.files("dark_factory.admin").joinpath("roles", f"{name}.md")
    if target.exists() or not source.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with resources.as_file(source) as path:
        shutil.copyfile(path, target)


def apply_team(store: FactoryStore, name: str) -> list[Agent]:
    """Hires the template's agents and fills the factory's slots. A slot already taken is not replaced: the agent
    holding it takes over the template's key (the template agents that would report to it go under it). Returns
    the hired agents."""
    model = load_team_template(name)
    for p in model.agents:
        _copy_role(store, p["role"])
    store.commit(f"roles of team template {name}")
    admin = AdminService(store)
    factory = store.load_factory()
    uuids: dict[str, str] = {}
    slots: dict[str, str] = {}
    hired: list[Agent] = []
    for p in model.agents:
        slot = p.get("slot")
        occupant = getattr(factory, slot) if slot else None
        if occupant:
            uuids[p["key"]] = occupant
            continue
        fields = {k: v for k, v in p.items() if k in AGENT_FIELDS}
        fields.setdefault("provider", Provider.CLAUDE.value)
        agent = admin.hire_agent(created_by="template:" + name, manager=uuids.get(p.get("manager", "")), **fields)
        uuids[p["key"]] = agent.uuid
        hired.append(agent)
        if slot:
            slots[slot] = agent.uuid
    changes: dict[str, Any] = {**slots, **model.factory}
    store.save_factory(replace(store.load_factory(), **changes))
    store.commit(f"factory: team template {name} ({len(hired)} agent(s))")
    return hired
