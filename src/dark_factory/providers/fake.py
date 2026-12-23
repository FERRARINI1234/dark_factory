from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

from dark_factory.providers.base import AdapterEvent, FilaDeEventos, SessaoSpec

Roteiro = Callable[[SessaoSpec, str], Awaitable[list[AdapterEvent]]]


class FakeAdapter:
    """Adaptador roteirizado para testes: cada mensagem recebida roda o roteiro, que pode chamar
    as ferramentas da fábrica e devolve os eventos do turno."""

    nome = "fake"

    def __init__(self, roteiro: Roteiro) -> None:
        self.roteiro = roteiro
        self._spec: SessaoSpec | None = None
        self._fila = FilaDeEventos()
        self._sessao_id: str | None = None
        self._turnos: asyncio.Queue[str] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self.recebidas: list[str] = []

    @property
    def sessao_id(self) -> str | None:
        return self._sessao_id

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None:
        self._spec = spec
        self._sessao_id = spec.retomar_id or f"fake-{spec.persona_uuid}"
        self._fila.publicar(AdapterEvent("sessao", {"sessao_id": self._sessao_id, "modelo": spec.modelo}))
        self._worker = asyncio.create_task(self._processar())
        await self.send(primeira_mensagem)

    async def _processar(self) -> None:
        assert self._spec is not None
        while True:
            mensagem = await self._turnos.get()
            self.recebidas.append(mensagem)
            try:
                for ev in await self.roteiro(self._spec, mensagem):
                    self._fila.publicar(ev)
            except Exception as exc:
                self._fila.publicar(AdapterEvent("erro", {"stderr": repr(exc)}))
            self._fila.publicar(AdapterEvent("fim_turno", {"resultado": "ok"}, custo_usd=0.001))

    async def send(self, mensagem: str) -> None:
        await self._turnos.put(mensagem)

    async def interrupt(self, mensagem: str) -> None:
        await self.send(mensagem)

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
        self._fila.encerrar()

    def eventos(self) -> AsyncIterator[AdapterEvent]:
        return self._fila.consumir()
