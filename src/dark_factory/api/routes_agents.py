from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dark_factory.admin.service import AdminService, InvalidManagement
from dark_factory.api.deps import orchestrator
from dark_factory.catalog.roles import Catalog, RoleNotFound
from dark_factory.domain.models import Message, MessageKind
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.isolation import IsolationLevel, effective_level
from dark_factory.store.codec import agent_to_meta
from dark_factory.store.factory_store import NotFound, now

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(orchestrator)]


class AgentData(BaseModel):
    name: str | None = None
    title: str | None = None
    provider: str | None = None
    model: str | None = None
    role: str | None = None
    manager: str | None = None
    skills: list[str] | None = None
    mcps: list[str] | None = None
    context_window_max: int | None = None
    can_hire: bool | None = None
    max_reports: int | None = None
    active: bool | None = None
    about: str | None = None
    personality: str | None = None


class RoleText(BaseModel):
    text: str


class Duplication(BaseModel):
    suffix: str


class ChatMessage(BaseModel):
    text: str
    urgent: bool = False


def _agent_api(orch: Orchestrator, agent_uuid: str) -> dict[str, Any]:
    p = orch.store.get_agent(agent_uuid)
    state = orch.telemetry.snapshot().get(p.uuid, {})
    return {
        **agent_to_meta(p),
        "about": p.about,
        "personality": p.personality,
        "isolation": effective_level(
            IsolationLevel(orch.store.load_committed_factory().isolation), p.provider.value
        ).value,
        "state": state,
    }


@router.get("/agents")
async def agents(orch: Orch) -> list[dict[str, Any]]:
    return [_agent_api(orch, p.uuid) for p in orch.store.list_agents()]


@router.get("/agents/{agent_uuid}")
async def agent(orch: Orch, agent_uuid: str) -> dict[str, Any]:
    try:
        data = _agent_api(orch, agent_uuid)
    except NotFound as exc:
        raise HTTPException(404, "agent not found") from exc
    folder = next(orch.store.root.joinpath("agents").glob(f"{agent_uuid}-*"))
    data["files"] = {
        name: (folder / name).read_text(encoding="utf-8") for name in ("AGENT.md", "MEMORY.md", "TASKS.md")
    }
    return data


def _without_nulls(d: AgentData) -> dict[str, Any]:
    return {k: v for k, v in d.model_dump().items() if v is not None}


@router.post("/agents", status_code=201)
async def hire_agent(orch: Orch, d: AgentData) -> dict[str, Any]:
    try:
        p = AdminService(orch.store).hire_agent(**_without_nulls(d))
    except (InvalidManagement, RoleNotFound, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    orch.events.publish("agent", agent=p.uuid, action="created")
    return _agent_api(orch, p.uuid)


@router.patch("/agents/{agent_uuid}")
async def edit_agent(orch: Orch, agent_uuid: str, d: AgentData) -> dict[str, Any]:
    try:
        AdminService(orch.store).edit_agent(agent_uuid, **_without_nulls(d))
    except NotFound as exc:
        raise HTTPException(404, "agent not found") from exc
    except (InvalidManagement, RoleNotFound, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if d.active is False:
        await orch.supervisor.close(agent_uuid)  # a disabled agent stops working
    orch.events.publish("agent", agent=agent_uuid, action="edited")
    return _agent_api(orch, agent_uuid)


@router.get("/agents/{agent_uuid}/chat")
async def conversation(orch: Orch, agent_uuid: str) -> list[dict[str, str]]:
    return orch.supervisor.conversation(agent_uuid)


@router.post("/agents/{agent_uuid}/resume", status_code=202)
async def resume_agent(orch: Orch, agent_uuid: str) -> dict[str, str]:
    """Unsticks the agent and resumes its session where it stopped."""
    try:
        p = orch.store.get_agent(agent_uuid)
    except NotFound as exc:
        raise HTTPException(404, "agent not found") from exc
    await orch.supervisor.resume_agent(p.uuid)
    return {"status": "resumed", "agent": p.name}


@router.post("/agents/{agent_uuid}/chat", status_code=202)
async def talk(orch: Orch, agent_uuid: str, m: ChatMessage) -> dict[str, str]:
    try:
        orch.store.get_agent(agent_uuid)
    except NotFound as exc:
        raise HTTPException(404, "agent not found") from exc
    orch.mailbox.deliver(
        Message(str(uuid.uuid4()), "owner", agent_uuid, MessageKind.MESSAGE, m.text, now(), urgent=m.urgent)
    )
    return {"status": "delivered"}


def _catalog(orch: Orchestrator) -> Catalog:
    return Catalog(orch.store.load_factory())


@router.get("/roles")
async def roles(orch: Orch) -> list[dict[str, Any]]:
    all_items = orch.store.list_agents()
    return [
        {
            "name": a.name,
            "description": a.description,
            "path": str(a.path),
            "source": a.source,
            "used_by": [p.name for p in Catalog.used_by(a, all_items)],
        }
        for a in _catalog(orch).list_all()
    ]


@router.get("/roles/{name}")
async def role(orch: Orch, name: str) -> dict[str, Any]:
    try:
        a = _catalog(orch).resolver(name)
    except RoleNotFound as exc:
        raise HTTPException(404, "role not found") from exc
    used = [p.name for p in Catalog.used_by(a, orch.store.list_agents())]
    return {"name": a.name, "path": str(a.path), "source": a.source, "text": a.text, "used_by": used}


@router.put("/roles/{name}")
async def save_role(orch: Orch, name: str, t: RoleText) -> dict[str, str]:
    cat = _catalog(orch)
    try:
        a = cat.save_text(cat.resolver(name), t.text)
    except RoleNotFound as exc:
        raise HTTPException(404, "role not found") from exc
    except ValueError as exc:
        raise HTTPException(422, f"invalid front matter: {exc}") from exc
    return {"name": a.name, "path": str(a.path)}


@router.post("/roles/{name}/duplicate", status_code=201)
async def duplicate_role(orch: Orch, name: str, d: Duplication) -> dict[str, str]:
    cat = _catalog(orch)
    try:
        a = cat.duplicate(cat.resolver(name), d.suffix)
    except RoleNotFound as exc:
        raise HTTPException(404, "role not found") from exc
    return {"name": a.name, "path": str(a.path)}
