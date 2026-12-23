from __future__ import annotations

from fastapi import Request

from dark_factory.orchestrator.runtime import Orquestrador


def orquestrador(request: Request) -> Orquestrador:
    orq: Orquestrador = request.app.state.orq
    return orq
