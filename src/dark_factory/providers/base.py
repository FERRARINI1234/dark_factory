from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import psutil

from dark_factory.providers.isolamento import Fronteira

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
    fronteira: Fronteira | None = None
    """O que a sessão pode tocar; None = sem isolamento (só os comandos negados)."""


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


async def iniciar_processo(
    spec: SessaoSpec, *args: str, cwd: Path, ambiente: dict[str, str] | None = None, **kw: Any
) -> asyncio.subprocess.Process:
    """Processo do provedor num grupo próprio (para matar também os filhos) e com o pid registrado.
    `ambiente` acrescenta variáveis às da sessão (ex.: o arquivo de configuração de uma CLI)."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        env={**ambiente_da_sessao(spec), **(ambiente or {})},
        start_new_session=True,
        limit=16 * 1024 * 1024,
        **kw,
    )
    spec.dir_runtime.mkdir(parents=True, exist_ok=True)
    (spec.dir_runtime / "pid").write_text(identidade_do_processo(proc.pid), encoding="utf-8")
    return proc


def identidade_do_processo(pid: int) -> str:
    """`<pid> <criado_em>`: o instante de criação distingue o processo de outro que reaproveite o pid."""
    with contextlib.suppress(psutil.Error):
        return f"{pid} {psutil.Process(pid).create_time()}"
    return str(pid)


def _sinalizar_grupo(proc: asyncio.subprocess.Process, sinal: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sinal)


async def encerrar_processo(proc: asyncio.subprocess.Process | None, espera: float = 5.0) -> None:
    """Encerra o processo e todo o seu grupo: SIGTERM, prazo, SIGKILL. Filhos que sobram também morrem."""
    if proc is None:
        return
    if proc.returncode is None:
        _sinalizar_grupo(proc, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), espera)
        except TimeoutError:
            _sinalizar_grupo(proc, signal.SIGKILL)
            await proc.wait()
    _sinalizar_grupo(proc, signal.SIGKILL)
