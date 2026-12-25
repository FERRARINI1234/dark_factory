from __future__ import annotations

from fastapi import Request

from dark_factory.orchestrator.runtime import Orchestrator


def orchestrator(request: Request) -> Orchestrator:
    orch: Orchestrator = request.app.state.orch
    return orch
