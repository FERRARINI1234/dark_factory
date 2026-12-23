"""Sobe um app ASGI num uvicorn de verdade e conversa com ele como cliente MCP."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from mcp import Client
from mcp.types import TextContent


@asynccontextmanager
async def servidor_no_ar(asgi: Any, prazo: float = 10.0) -> AsyncIterator[str]:
    """Serve `asgi` em 127.0.0.1 numa porta escolhida pelo sistema e devolve a URL base.

    A porta 0 evita a corrida de "achar uma porta livre e depois abrir": quem escolhe é o próprio bind.
    """
    servidor = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=0, log_level="warning"))
    tarefa = asyncio.create_task(servidor.serve())
    try:
        async with asyncio.timeout(prazo):
            while not servidor.started:
                await asyncio.sleep(0.01)
        porta = servidor.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{porta}"
    finally:
        servidor.should_exit = True
        await tarefa


async def chamar_ferramenta(url: str, ferramenta: str, **args: object) -> tuple[bool, str]:
    """Chama uma ferramenta MCP em `url` e devolve `(deu_erro, texto_da_resposta)`."""
    async with Client(url) as cliente:
        r = await cliente.call_tool(ferramenta, dict(args))
    return r.is_error, "".join(b.text for b in r.content if isinstance(b, TextContent))
