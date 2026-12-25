"""Task board: read only. The flow changes a task's status, never the board."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.admin.board import read_board, task_card
from dark_factory.api.deps import orchestrator
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.store.factory_store import NotFound, now
from dark_factory.telemetry.timeline import Timeline, describe

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(orchestrator)]


@router.get("/board")
async def board(orch: Orch) -> dict[str, Any]:
    """Every task of the open specs, by status, with time in the column, running checks and what is stalled."""
    running = orch.running_checks.now()  # copied on the event loop; reading the files goes to a thread
    board = await asyncio.to_thread(read_board, orch.store, running, now(), orch.in_turn())
    return board.as_dict()


@router.get("/specs/{spec_id}/tasks/{task_id}")
async def task(orch: Orch, spec_id: str, task_id: str) -> dict[str, Any]:
    """One task for the board drawer: the card, the body and its history on the timeline."""
    spec_id, task_id = spec_id.upper(), task_id.upper()
    try:
        orch.store.get_spec(spec_id)
        t = orch.store.get_task(spec_id, task_id)
    except NotFound as exc:
        raise HTTPException(404, f"task {spec_id}/{task_id} does not exist") from exc
    card = await asyncio.to_thread(task_card, orch.store, orch.running_checks.now(), t, now(), orch.in_turn())
    names = {p.uuid: p.name for p in orch.store.list_agents()}
    events = sorted(
        (ev for ev in Timeline(orch.store.runtime).of_spec(spec_id) if ev.get("task") == task_id),
        key=lambda e: e["at"],
    )
    return {
        **card.as_dict(),
        "body": t.body,
        "depends_on": list(t.depends_on),
        "commit": t.commit,
        "events": [{"at": ev["at"], "kind": ev["kind"], "text": describe(ev, names)} for ev in events],
    }
