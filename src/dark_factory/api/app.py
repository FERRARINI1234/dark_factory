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
    routes_agents,
    routes_board,
    routes_factory,
    routes_history,
    routes_knowledge,
    routes_report,
)
from dark_factory.mcp_server.server import ASGIApp, Scope, app_mcp
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.orchestrator.watchdog import watch_host, watch_turns


def _ui_folder() -> Path:
    return Path(str(resources.files("dark_factory").joinpath("ui")))


async def _watch_requests(orch: Orchestrator, interval: float) -> None:
    while True:
        orch.intake.deliver_pending()
        await asyncio.sleep(interval)


def create_app(orch: Orchestrator, mcps: tuple[MCPServer, ...] = (), requests_interval: float = 2.0) -> FastAPI:
    """REST API + SSE + UI. The lifespan runs the session manager of each MCP in `mcps`;
    use `with_mcp` to serve /mcp/<token> and /admin/<token> in the same process."""

    @contextlib.asynccontextmanager
    async def cycle(_: FastAPI) -> AsyncIterator[None]:
        watches = asyncio.create_task(_watch_requests(orch, requests_interval))
        watchdog = asyncio.create_task(watch_turns(orch.supervisor, orch.idleness))
        host = asyncio.create_task(watch_host(orch.flow))
        async with contextlib.AsyncExitStack() as stack:
            for mcp in mcps:
                await stack.enter_async_context(mcp.session_manager.run())
            orch.scheduler.resume_after_restart()
            try:
                yield
            finally:
                watches.cancel()
                watchdog.cancel()
                host.cancel()
                await orch.stop()

    app = FastAPI(title="Dark Factory", lifespan=cycle)
    app.state.orch = orch
    app.include_router(routes_factory.router)
    app.include_router(routes_agents.router)
    app.include_router(routes_knowledge.router)
    app.include_router(routes_board.router)
    app.include_router(routes_history.router)
    app.include_router(routes_report.router)
    app.include_router(events.router)
    ui = _ui_folder()
    if ui.is_dir():
        app.mount("/", StaticFiles(directory=ui, html=True), name="ui")
    return app


class Dispatcher:
    """A single server: /mcp/... goes to the factory MCP, /admin/... to the admin MCP and everything else
    (and the lifespan) to the API."""

    def __init__(self, api: FastAPI, routes: dict[str, ASGIApp]) -> None:
        self.api = api
        self.routes = routes

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            for prefix, app in self.routes.items():
                if scope["path"].startswith(prefix + "/"):
                    await app(scope, receive, send)
                    return
        await self.api(scope, receive, send)


def with_mcp(
    orch: Orchestrator, mcp: MCPServer, admin: MCPServer | None = None, requests_interval: float = 2.0
) -> Dispatcher:
    routes: dict[str, ASGIApp] = {"/mcp": app_mcp(mcp, "/mcp")[1]}
    if admin is not None:
        routes["/admin"] = app_mcp(admin, "/admin")[1]
    servers = (mcp, admin) if admin is not None else (mcp,)
    return Dispatcher(create_app(orch, servers, requests_interval), routes)
