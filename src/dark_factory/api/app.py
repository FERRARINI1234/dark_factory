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

from dark_factory.api import (
    events,
    routes_cerebro,
    routes_fabrica,
    routes_lineage,
    routes_personas,
    routes_quadro,
    routes_relatorio,
)
from dark_factory.mcp_server.server import ASGIApp, Escopo, app_mcp
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.watchdog import vigiar_host, vigiar_turnos


def _pasta_ui() -> Path:
    return Path(str(resources.files("dark_factory").joinpath("ui")))


async def _vigiar_demandas(orq: Orquestrador, intervalo: float) -> None:
    while True:
        orq.intake.entregar_pendentes()
        await asyncio.sleep(intervalo)


def criar_app(orq: Orquestrador, mcps: tuple[MCPServer, ...] = (), intervalo_demandas: float = 2.0) -> FastAPI:
    """API REST + SSE + UI. O lifespan roda o gerenciador de sessões de cada MCP em `mcps`;
    use `com_mcp` para servir /mcp/<token> e /admin/<token> no mesmo processo."""

    @contextlib.asynccontextmanager
    async def ciclo(_: FastAPI) -> AsyncIterator[None]:
        vigia = asyncio.create_task(_vigiar_demandas(orq, intervalo_demandas))
        watchdog = asyncio.create_task(vigiar_turnos(orq.supervisor, orq.ociosidade))
        host = asyncio.create_task(vigiar_host(orq.fluxo))
        async with contextlib.AsyncExitStack() as pilha:
            for mcp in mcps:
                await pilha.enter_async_context(mcp.session_manager.run())
            orq.agendador.retomar_apos_reinicio()
            try:
                yield
            finally:
                vigia.cancel()
                watchdog.cancel()
                host.cancel()
                await orq.parar()

    app = FastAPI(title="dark_factory", lifespan=ciclo)
    app.state.orq = orq
    app.include_router(routes_fabrica.router)
    app.include_router(routes_personas.router)
    app.include_router(routes_cerebro.router)
    app.include_router(routes_quadro.router)
    app.include_router(routes_lineage.router)
    app.include_router(routes_relatorio.router)
    app.include_router(events.router)
    ui = _pasta_ui()
    if ui.is_dir():
        app.mount("/", StaticFiles(directory=ui, html=True), name="ui")
    return app


class Despachante:
    """Um só servidor: /mcp/... vai para o MCP da fábrica, /admin/... para o MCP de administração e o
    resto (e o lifespan) para a API."""

    def __init__(self, api: FastAPI, rotas: dict[str, ASGIApp]) -> None:
        self.api = api
        self.rotas = rotas

    async def __call__(self, scope: Escopo, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            for prefixo, app in self.rotas.items():
                if scope["path"].startswith(prefixo + "/"):
                    await app(scope, receive, send)
                    return
        await self.api(scope, receive, send)


def com_mcp(
    orq: Orquestrador, mcp: MCPServer, admin: MCPServer | None = None, intervalo_demandas: float = 2.0
) -> Despachante:
    rotas: dict[str, ASGIApp] = {"/mcp": app_mcp(mcp, "/mcp")[1]}
    if admin is not None:
        rotas["/admin"] = app_mcp(admin, "/admin")[1]
    servidores = (mcp, admin) if admin is not None else (mcp,)
    return Despachante(criar_app(orq, servidores, intervalo_demandas), rotas)
