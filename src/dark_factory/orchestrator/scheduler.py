from __future__ import annotations

import asyncio
from collections import deque
from uuid import uuid4

from dark_factory.domain.models import Mensagem, StatusSpec, StatusTarefa, TipoMensagem
from dark_factory.orchestrator.brakes import Freios
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.orchestrator.orcamento import Orcamento
from dark_factory.orchestrator.supervisor import REMETENTE, SupervisorSessoes
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora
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
        orcamento: Orcamento | None = None,
    ) -> None:
        self.store = store
        self.orcamento = orcamento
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

    def retomar_apos_reinicio(self) -> None:
        """No serve: quem tinha trabalho em aberto retoma a própria sessão, com a lista do que está pendente."""
        for p in self.store.listar_personas():
            if not p.ativo or self.supervisor.travada(p.uuid):
                continue
            pendencias = self._pendencias(p.uuid)
            estado = self.supervisor.estados.ler(p.uuid)
            if estado.em_turno and estado.ultima_entrada:
                pendencias.append(f"o turno em andamento foi interrompido; a entrada era:\n\n{estado.ultima_entrada}")
            if pendencias or self.mailbox.pendentes(p.uuid):
                self.supervisor.marcar_para_retomar(p.uuid)
            if pendencias:
                lista = "\n".join(f"- {x}" for x in pendencias)
                self.mailbox.entregar(
                    Mensagem(
                        id=str(uuid4()),
                        de=REMETENTE,
                        para=p.uuid,
                        tipo=TipoMensagem.SISTEMA,
                        texto=f"[dark_factory] A fábrica reiniciou. Retome de onde parou. Suas pendências:\n{lista}",
                        criada_em=agora(),
                    )
                )
        self.retomar_todas()

    def _pendencias(self, uuid: str) -> list[str]:
        saida = []
        for spec in self.store.listar_specs():
            if spec.status in (StatusSpec.ARQUIVADA, StatusSpec.MERGEADA):
                continue
            for t in self.store.listar_tarefas(spec.id):
                if t.status is StatusTarefa.DOING and t.responsavel == uuid and not t.aguardando_revisao:
                    saida.append(f'{spec.id}/{t.id} "{t.titulo}" está em andamento com você')
                elif t.status is StatusTarefa.DOING and t.aguardando_revisao and t.revisor == uuid:
                    saida.append(f'{spec.id}/{t.id} "{t.titulo}" aguarda a sua revisão (integrar ou devolver)')
        return saida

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
            # mensagem retida pelo orçamento não conta: ela não vai ser entregue agora
            urgente = any(m.urgente and not self._retida(m) for m in pendentes)
            if self.supervisor.ocupada(uuid) and not urgente:
                return
            paralelismo = self.store.carregar_fabrica().paralelismo_max
            if not self.supervisor.ocupada(uuid) and self.supervisor.quantidade_ocupadas >= paralelismo:
                if uuid not in self.fila:
                    self.fila.append(uuid)
                return
            livres = self._sem_as_retidas(pendentes)
            self.mailbox.confirmar(uuid, len(pendentes))
            if not livres:
                return
            texto = formatar_turno(livres, self.store)
            pendentes = livres
        self.eventos.publicar("turno", persona=uuid, mensagens=len(pendentes))
        await self.supervisor.enviar(uuid, texto, urgente=urgente)

    def _retida(self, m: Mensagem) -> bool:
        return self.orcamento is not None and self.orcamento.bloqueada(m.spec)

    def _sem_as_retidas(self, pendentes: list[Mensagem]) -> list[Mensagem]:
        """Guarda as mensagens de specs bloqueadas pelo orçamento e devolve as demais."""
        if self.orcamento is None:
            return pendentes
        livres = []
        for m in pendentes:
            if self._retida(m):
                self.orcamento.reter(m)
            else:
                livres.append(m)
        return livres

    @property
    def em_andamento(self) -> bool:
        """Algo ainda vai acontecer sem estímulo de fora: turno em curso, entrega pendente ou retomada agendada."""
        return bool(self._tarefas or self.supervisor.retomadas_pendentes) or self.supervisor.quantidade_ocupadas > 0
