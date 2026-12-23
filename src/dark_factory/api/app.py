from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from mcp.server import MCPServer

from dark_factory.api import events, routes_fabrica, routes_personas
from dark_factory.mcp_server.server import ASGIApp, Escopo, app_mcp
from dark_factory.orchestrator.runtime import Orquestrador


def _pasta_ui() -> Path:
    return Path(str(resources.files("dark_factory").joinpath("ui")))


async def _vigiar_demandas(orq: Orquestrador, intervalo: float) -> None:
    while True:
        orq.intake.entregar_pendentes()
        await asyncio.sleep(intervalo)


def criar_app(orq: Orquestrador, mcp: MCPServer | None = None, intervalo_demandas: float = 2.0) -> FastAPI:
    """API REST + SSE + UI. Com `mcp`, o lifespan também roda o gerenciador de sessões do MCP;
    use `com_mcp` para servir /mcp/<token> no mesmo processo."""

    @contextlib.asynccontextmanager
    async def ciclo(_: FastAPI) -> AsyncIterator[None]:
        vigia = asyncio.create_task(_vigiar_demandas(orq, intervalo_demandas))
        async with contextlib.AsyncExitStack() as pilha:
            if mcp is not None:
                await pilha.enter_async_context(mcp.session_manager.run())
            orq.agendador.retomar_todas()
            try:
                yield
            finally:
                vigia.cancel()
                await orq.parar()

    app = FastAPI(title="dark_factory", lifespan=ciclo)
    app.state.orq = orq
    app.include_router(routes_fabrica.router)
    app.include_router(routes_personas.router)
    app.include_router(events.router)
    ui = _pasta_ui()
    if ui.is_dir():
        app.mount("/", StaticFiles(directory=ui, html=True), name="ui")
    return app


class Despachante:
    """Um só servidor: /mcp/... vai para o MCP da fábrica; o resto (e o lifespan) para a API."""

    def __init__(self, api: FastAPI, mcp: ASGIApp) -> None:
        self.api = api
        self.mcp = mcp

    async def __call__(self, scope: Escopo, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/mcp/"):
            await self.mcp(scope, receive, send)
        else:
            await self.api(scope, receive, send)


def com_mcp(orq: Orquestrador, mcp: MCPServer, intervalo_demandas: float = 2.0) -> Despachante:
    _, asgi_mcp = app_mcp(mcp)
    return Despachante(criar_app(orq, mcp, intervalo_demandas), asgi_mcp)
