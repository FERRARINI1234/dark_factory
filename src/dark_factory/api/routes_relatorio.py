"""Relatório de entregas por período: specs, pull requests, primeira revisão, tempo e custo."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.admin.relatorio import Periodo, ler_relatorio, periodo_de
from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import agora

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]


def _periodo(desde: str | None, ate: str | None) -> Periodo:
    try:
        return periodo_de(desde, ate, agora())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/relatorio")
async def relatorio(orq: Orq, desde: str | None = None, ate: str | None = None) -> dict[str, Any]:
    """`desde`: 7d, 30d, 90d ou data ISO (vazio: tudo); `ate`: data ISO (vazio: agora)."""
    return await asyncio.to_thread(ler_relatorio, orq.store, _periodo(desde, ate), agora())
