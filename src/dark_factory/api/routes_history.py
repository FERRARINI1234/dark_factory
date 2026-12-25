"""Spec history: numbers, stages, tasks with their markers, and commits, from the request to the merge."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.admin.history import read_history
from dark_factory.api.deps import orchestrator
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import NotFound, now

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(orchestrator)]


@router.get("/specs/{spec_id}/history")
async def history(orch: Orch, spec_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(read_history, orch.store, spec_id.upper(), now())
    except NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
