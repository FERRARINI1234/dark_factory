"""Lineage da spec: números, etapas, tarefas com suas marcas e commits, da demanda ao merge."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.admin.lineage import ler_lineage
from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import NaoEncontrado, agora

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]


@router.get("/specs/{spec_id}/lineage")
async def lineage(orq: Orq, spec_id: str) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(ler_lineage, orq.store, spec_id.upper(), agora())
    except NaoEncontrado as exc:
        raise HTTPException(404, str(exc)) from exc
