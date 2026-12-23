from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable

from dark_factory.providers.base import AdapterEvent, FilaDeEventos, SessaoSpec

Roteiro = Callable[[SessaoSpec, str], Awaitable[list[AdapterEvent]]]

_MARCA = "_fake"


def travar() -> AdapterEvent:
    """No roteiro: o turno nunca termina (simula um provedor pendurado)."""
    return AdapterEvent("erro", {_MARCA: "travar"})


def cair(codigo: int = 1) -> AdapterEvent:
    """No roteiro: o processo do provedor morre sem terminar o turno."""
    return AdapterEvent("encerrada", {_MARCA: "cair", "codigo": codigo, "inesperada": True})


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
        self.retomou_de: str | None = None

    @property
    def sessao_id(self) -> str | None:
        return self._sessao_id

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None:
        self._spec = spec
        self.retomou_de = spec.retomar_id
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
                eventos = await self.roteiro(self._spec, mensagem)
            except Exception as exc:
                eventos = [AdapterEvent("erro", {"stderr": repr(exc)})]
            for ev in eventos:
                marca = ev.dados.pop(_MARCA, None)
                if marca == "travar":
                    await asyncio.Event().wait()
                self._fila.publicar(ev)
                if marca == "cair":
                    return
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
