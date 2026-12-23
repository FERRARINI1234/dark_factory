from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

TipoEvento = Literal["sessao", "texto", "ferramenta", "uso", "fim_turno", "erro", "encerrada"]


@dataclass(frozen=True, slots=True)
class AdapterEvent:
    tipo: TipoEvento
    dados: dict[str, Any] = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cache: int = 0
    contexto: int | None = None
    custo_usd: float | None = None


@dataclass(frozen=True, slots=True)
class SessaoSpec:
    persona_uuid: str
    cwd: Path
    modelo: str
    contexto_md: Path
    dir_runtime: Path
    mcp_servers: dict[str, dict[str, Any]]
    retomar_id: str | None = None
    negar_comandos: tuple[str, ...] = ()


VARIAVEL_PERSONA = "DARK_FACTORY_PERSONA"


def ambiente_da_sessao(spec: SessaoSpec) -> dict[str, str]:
    """Ambiente do processo do provedor: marca que é uma persona (a CLI recusa serve/init dentro dela)."""
    return {**os.environ, VARIAVEL_PERSONA: spec.persona_uuid}


class ProviderAdapter(Protocol):
    nome: str

    @property
    def sessao_id(self) -> str | None: ...

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None: ...
    async def send(self, mensagem: str) -> None: ...
    async def interrupt(self, mensagem: str) -> None: ...
    async def stop(self) -> None: ...
    def eventos(self) -> AsyncIterator[AdapterEvent]: ...


_FIM = object()


class FilaDeEventos:
    """Fila compartilhada pelos adaptadores: leitores empurram, o supervisor consome."""

    def __init__(self) -> None:
        self._fila: asyncio.Queue[object] = asyncio.Queue()

    def publicar(self, evento: AdapterEvent) -> None:
        self._fila.put_nowait(evento)

    def encerrar(self) -> None:
        self._fila.put_nowait(_FIM)

    async def consumir(self) -> AsyncIterator[AdapterEvent]:
        while True:
            item = await self._fila.get()
            if item is _FIM:
                return
            assert isinstance(item, AdapterEvent)
            yield item


async def ler_ndjson(stream: asyncio.StreamReader) -> AsyncIterator[dict[str, Any]]:
    while linha := await stream.readline():
        texto = linha.decode(errors="replace").strip()
        if not texto:
            continue
        try:
            yield json.loads(texto)
        except json.JSONDecodeError:
            yield {"type": "_nao_json", "texto": texto}


async def encerrar_processo(proc: asyncio.subprocess.Process | None, espera: float = 5.0) -> None:
    if proc is None or proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), espera)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
