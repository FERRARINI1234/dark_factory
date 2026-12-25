from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sse_starlette.sse import EventSourceResponse

from dark_factory.api.deps import orchestrator
from dark_factory.orchestrator.runtime import Orchestrator

router = APIRouter()


@router.get("/api/events")
async def events(orch: Annotated[Orchestrator, Depends(orchestrator)]) -> EventSourceResponse:
    async def flow() -> AsyncIterator[dict[str, Any]]:
        async for ev in orch.events.subscribe():
            yield {"event": ev.kind, "data": json.dumps({**ev.data, "at": ev.at.isoformat()}, default=str)}

    return EventSourceResponse(flow(), ping=15)
