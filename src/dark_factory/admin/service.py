from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from dark_factory.catalog.roles import Catalog
from dark_factory.domain.models import Agent, Priority, Provider, Request
from dark_factory.store.factory_store import FactoryStore, now


class InvalidManagement(ValueError):
    pass


EDITABLE_FIELDS = {
    "name",
    "title",
    "manager",
    "provider",
    "model",
    "role",
    "skills",
    "mcps",
    "context_window_max",
    "can_hire",
    "max_reports",
    "active",
    "about",
    "personality",
}


class AdminService:
    """Management of agents, roles and requests. Used by the CLI, the API, the admin MCP and the agents' own
    hire_agent tool."""

    def __init__(self, store: FactoryStore) -> None:
        self.store = store

    @property
    def catalog(self) -> Catalog:
        return Catalog(self.store.load_factory())

    def _validate(self, agent: Agent) -> None:
        if not agent.name.strip() or not agent.title.strip():
            raise InvalidManagement("name and title are required")
        if agent.manager and agent.manager not in {p.uuid for p in self.store.list_agents()}:
            raise InvalidManagement(f"manager {agent.manager} does not exist")
        if agent.manager == agent.uuid:
            raise InvalidManagement("an agent cannot be its own manager")
        self.catalog.resolver(agent.role)

    def hire_agent(self, created_by: str | None = None, **fields: Any) -> Agent:
        fields.setdefault("uuid", str(uuid.uuid4()))
        fields["provider"] = Provider(fields["provider"])
        fields["skills"] = tuple(fields.get("skills") or ())
        fields["mcps"] = tuple(fields.get("mcps") or ())
        agent = Agent(created_by=created_by, **fields)
        self._validate(agent)
        self.store.save_agent(agent)
        self.store.commit(f"agent: hire {agent.name} ({agent.title})")
        return agent

    def edit_agent(self, agent_uuid: str, **changes: Any) -> Agent:
        invalid = set(changes) - EDITABLE_FIELDS
        if invalid:
            raise InvalidManagement(f"fields not editable: {', '.join(sorted(invalid))}")
        if "provider" in changes:
            changes["provider"] = Provider(changes["provider"])
        for field_name in ("skills", "mcps"):
            if field_name in changes:
                changes[field_name] = tuple(changes[field_name])
        agent = replace(self.store.get_agent(agent_uuid), **changes)
        self._validate(agent)
        self.store.save_agent(agent)
        self.store.commit(f"agent: edit {agent.name}")
        return agent

    def reports(self, agent_uuid: str) -> list[Agent]:
        return [p for p in self.store.list_agents() if p.manager == agent_uuid and p.active]

    def submit_request(
        self, title: str, text: str, source: str, priority: str = "normal", issue: str | None = None
    ) -> Request:
        if priority not in set(Priority):
            raise ValueError(f"unknown priority {priority!r}: use {', '.join(Priority)}")
        request = self.store.submit_request(
            Request(
                file="",
                title=title,
                text=text,
                source=source,
                created_at=now(),
                priority=priority,
                issue=issue,
            )
        )
        self.store.commit(f"request: {title}")
        return request
