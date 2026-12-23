from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sse_starlette.sse import EventSourceResponse

from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador

router = APIRouter()


@router.get("/api/events")
async def eventos(orq: Annotated[Orquestrador, Depends(orquestrador)]) -> EventSourceResponse:
    async def fluxo() -> AsyncIterator[dict[str, Any]]:
        async for ev in orq.eventos.assinar():
            yield {"event": ev.tipo, "data": json.dumps({**ev.dados, "em": ev.em.isoformat()}, default=str)}

    return EventSourceResponse(fluxo(), ping=15)
