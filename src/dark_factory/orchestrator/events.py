from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Evento:
    tipo: str
    dados: dict[str, Any]
    em: datetime = field(default_factory=lambda: datetime.now().astimezone())


class EventBus:
    """Barramento em processo: publicar é síncrono; cada assinante recebe numa fila própria."""

    def __init__(self) -> None:
        self._assinantes: set[asyncio.Queue[Evento]] = set()
        self._ouvintes: list[Callable[[Evento], None]] = []

    def ouvir(self, ouvinte: Callable[[Evento], None]) -> None:
        """Ouvinte síncrono, chamado na hora da publicação (para gravar, não para trabalho demorado)."""
        self._ouvintes.append(ouvinte)

    def publicar(self, tipo: str, **dados: Any) -> None:
        evento = Evento(tipo, dados)
        for ouvinte in self._ouvintes:
            ouvinte(evento)
        for fila in self._assinantes:
            fila.put_nowait(evento)

    async def assinar(self) -> AsyncIterator[Evento]:
        fila: asyncio.Queue[Evento] = asyncio.Queue()
        self._assinantes.add(fila)
        try:
            while True:
                yield await fila.get()
        finally:
            self._assinantes.discard(fila)
