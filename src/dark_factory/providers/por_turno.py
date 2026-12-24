"""Base dos provedores que abrem um processo da CLI por turno e continuam a conversa por um id de sessão
(Cursor, OpenCode). Cada subclasse diz como montar a linha de comando e como traduzir uma linha do stream."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from dark_factory.providers.base import (
    AdapterEvent,
    FilaDeEventos,
    SessaoSpec,
    encerrar_processo,
    iniciar_processo,
    ler_ndjson,
)


class AdaptadorPorTurno(ABC):
    nome: str

    def __init__(self, binario: str) -> None:
        self.binario = binario
        self._spec: SessaoSpec | None = None
        self._sessao_id: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._turno: asyncio.Task[None] | None = None
        self._pendentes: list[str] = []
        self._fila = FilaDeEventos()
        self._parando = False

    @property
    def sessao_id(self) -> str | None:
        return self._sessao_id

    @abstractmethod
    def argumentos(self, spec: SessaoSpec, mensagem: str) -> list[str]:
        """Linha de comando de um turno; com `self._sessao_id`, continua a conversa."""

    @abstractmethod
    def traduzir_evento(self, bruto: dict[str, Any]) -> list[AdapterEvent]:
        """Uma linha do stream da CLI em eventos da fábrica; o turno acaba no evento `fim_turno`."""

    @abstractmethod
    def preparar(self, spec: SessaoSpec) -> None:
        """Arquivos que a CLI lê (MCPs, regras, contexto), escritos uma vez no início da sessão."""

    def mensagem_inicial(self, spec: SessaoSpec, mensagem: str) -> str:
        return mensagem

    def pasta_do_processo(self, spec: SessaoSpec) -> Path:
        return spec.cwd

    def ambiente(self, spec: SessaoSpec) -> dict[str, str]:
        return {}

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None:
        self._spec = spec
        self._sessao_id = spec.retomar_id
        self.preparar(spec)
        self._disparar(self.mensagem_inicial(spec, primeira_mensagem))

    def _disparar(self, mensagem: str) -> None:
        self._turno = asyncio.create_task(self._rodar_turno(mensagem))

    async def _rodar_turno(self, mensagem: str) -> None:
        """Um turno; qualquer falha vira `erro` e `encerrada`, para a persona não ficar marcada como ocupada."""
        try:
            await self._turno_do_processo(mensagem)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._pendentes.clear()
            self._fila.publicar(AdapterEvent("erro", {"mensagem": f"{type(exc).__name__}: {exc}"}))
            self._fila.publicar(AdapterEvent("encerrada", {"codigo": None, "inesperada": True}))

    async def _turno_do_processo(self, mensagem: str) -> None:
        assert self._spec is not None
        self._proc = await iniciar_processo(
            self._spec,
            *self.argumentos(self._spec, mensagem),
            cwd=self.pasta_do_processo(self._spec),
            ambiente=self.ambiente(self._spec),
            stdin=asyncio.subprocess.DEVNULL,  # com o stdin aberto, algumas CLIs esperam entrada e travam
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert self._proc.stdout is not None
        # stderr lido em paralelo: lido só no fim, uma CLI que escreve muito nele enche o pipe e trava o turno
        erros = asyncio.create_task(self._proc.stderr.read()) if self._proc.stderr else None
        terminou = False
        async for bruto in ler_ndjson(self._proc.stdout):
            for ev in self.traduzir_evento(bruto):
                if ev.dados.get("sessao_id"):
                    self._sessao_id = ev.dados["sessao_id"]
                terminou = terminou or ev.tipo == "fim_turno"
                self._fila.publicar(ev)
        codigo = await self._proc.wait()
        saida_de_erro = (await erros) if erros else b""
        if self._parando:
            return
        if codigo != 0:
            erro = saida_de_erro.decode(errors="replace")[-2000:]
            self._fila.publicar(AdapterEvent("erro", {"codigo": codigo, "stderr": erro}))
        if not terminou:  # o processo do turno morreu sem o fim do turno: a sessão caiu
            self._pendentes.clear()
            self._fila.publicar(AdapterEvent("encerrada", {"codigo": codigo, "inesperada": True}))
            return
        if self._pendentes:
            self._disparar("\n\n".join(self._pendentes))
            self._pendentes.clear()

    async def send(self, mensagem: str) -> None:
        if self._turno and not self._turno.done():
            self._pendentes.append(mensagem)
        else:
            self._disparar(mensagem)

    async def interrupt(self, mensagem: str) -> None:
        self._parando = True
        await encerrar_processo(self._proc)
        if self._turno:
            await self._turno
        self._parando = False
        self._disparar(mensagem)

    async def stop(self) -> None:
        self._parando = True
        await encerrar_processo(self._proc)
        if self._turno:
            await self._turno
        self._fila.encerrar()

    def eventos(self) -> AsyncIterator[AdapterEvent]:
        return self._fila.consumir()
