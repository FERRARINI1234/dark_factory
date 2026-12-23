from __future__ import annotations

import asyncio
from collections import deque

from dark_factory.domain.models import Mensagem
from dark_factory.orchestrator.brakes import Freios
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.orchestrator.supervisor import SupervisorSessoes
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado
from dark_factory.telemetry.index import Telemetria


def formatar_turno(mensagens: list[Mensagem], store: FactoryStore) -> str:
    blocos = []
    for m in mensagens:
        try:
            autor = store.obter_persona(m.de)
            de = f"{autor.nome} ({autor.funcao})"
        except NaoEncontrado:
            de = {"usuario": "o usuário dono da fábrica", "dark_factory": "a fábrica"}.get(m.de, m.de)
        ref = " · ".join(x for x in (m.spec, m.tarefa) if x)
        cabecalho = f"[{m.tipo.value} de {de}{' · ' + ref if ref else ''}{' · URGENTE' if m.urgente else ''}]"
        blocos.append(f"{cabecalho}\n{m.texto}")
    return "\n\n".join(blocos)


class Agendador:
    """Acorda personas com mensagens pendentes, respeitando freios e o paralelismo máximo."""

    def __init__(
        self,
        store: FactoryStore,
        mailbox: Mailbox,
        supervisor: SupervisorSessoes,
        freios: Freios,
        telemetria: Telemetria,
        eventos: EventBus,
    ) -> None:
        self.store = store
        self.mailbox = mailbox
        self.supervisor = supervisor
        self.freios = freios
        self.telemetria = telemetria
        self.eventos = eventos
        self.fila: deque[str] = deque()
        self._lock = asyncio.Lock()
        self._tarefas: set[asyncio.Task[None]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def acordar(self, uuid: str) -> None:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            if self._loop is None:
                raise
            self._loop.call_soon_threadsafe(self.acordar, uuid)
            return
        tarefa = self._loop.create_task(self._tentar(uuid))
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)

    def ao_entregar(self, mensagem: Mensagem) -> None:
        self.acordar(mensagem.para)

    def ao_ficar_ociosa(self, uuid: str) -> None:
        self.acordar(uuid)
        while self.fila:
            self.acordar(self.fila.popleft())

    def retomar_todas(self) -> None:
        for p in self.store.listar_personas():
            self.acordar(p.uuid)

    async def _tentar(self, uuid: str) -> None:
        async with self._lock:
            if self.freios.verificar_teto(self.telemetria.custo_total):
                self.eventos.publicar("fabrica", pausada=True, motivo=self.freios.motivo)
            if self.freios.pausada:
                return
            pendentes = self.mailbox.pendentes(uuid)
            if not pendentes:
                return
            if not self.store.obter_persona(uuid).ativo or self.supervisor.travada(uuid):
                return
            urgente = any(m.urgente for m in pendentes)
            if self.supervisor.ocupada(uuid) and not urgente:
                return
            paralelismo = self.store.carregar_fabrica().paralelismo_max
            if not self.supervisor.ocupada(uuid) and self.supervisor.quantidade_ocupadas >= paralelismo:
                if uuid not in self.fila:
                    self.fila.append(uuid)
                return
            self.mailbox.confirmar(uuid, len(pendentes))
            texto = formatar_turno(pendentes, self.store)
        self.eventos.publicar("turno", persona=uuid, mensagens=len(pendentes))
        await self.supervisor.enviar(uuid, texto, urgente=urgente)

    @property
    def em_andamento(self) -> bool:
        return bool(self._tarefas) or self.supervisor.quantidade_ocupadas > 0
