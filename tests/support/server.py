"""Starts an ASGI app on a real uvicorn and talks to it as an MCP client."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from mcp import Client
from mcp.types import TextContent


@asynccontextmanager
async def running_server(asgi: Any, deadline: float = 10.0) -> AsyncIterator[str]:
    """Serves `asgi` on 127.0.0.1 on a port chosen by the system and yields the base URL.

    Port 0 avoids the "find a free port, then open it" race: the bind itself picks the port.
    """
    server = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(deadline):
            while not server.started:
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def call_tool(url: str, tool: str, **args: object) -> tuple[bool, str]:
    """Calls an MCP tool at `url` and returns `(is_error, response_text)`."""
    async with Client(url) as client:
        r = await client.call_tool(tool, dict(args))
    return r.is_error, "".join(b.text for b in r.content if isinstance(b, TextContent))
