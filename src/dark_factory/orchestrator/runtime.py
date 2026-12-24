from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from dark_factory.admin.panorama import AoVivo
from dark_factory.domain.models import Persona
from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens
from dark_factory.mcp_server.tools import FerramentasFabrica, FluxoSpec
from dark_factory.notify.notificador import Notificador
from dark_factory.orchestrator.brakes import Freios
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.intake import Intake
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.orchestrator.ociosidade import Ociosidade
from dark_factory.orchestrator.orcamento import Orcamento
from dark_factory.orchestrator.scheduler import Agendador
from dark_factory.orchestrator.supervisor import SupervisorSessoes
from dark_factory.providers.base import ProviderAdapter
from dark_factory.quality.gates import GatesEmCurso
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.index import Telemetria
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo


@dataclass
class Orquestrador:
    """Raiz de composição de uma fábrica em execução."""

    store: FactoryStore
    eventos: EventBus
    telemetria: Telemetria
    tokens: Tokens
    worktrees: Worktrees
    integracao: Integracao
    mailbox: Mailbox
    freios: Freios
    supervisor: SupervisorSessoes
    agendador: Agendador
    ferramentas: FerramentasFabrica = field(init=False)
    intake: Intake = field(init=False)
    ociosidade: Ociosidade = field(init=False)
    notificador: Notificador = field(init=False)
    fluxo: FluxoSpec = field(init=False)
    orcamento: Orcamento = field(init=False)
    gates_em_curso: GatesEmCurso = field(init=False)

    @classmethod
    def montar(
        cls,
        store: FactoryStore,
        url_mcp: str,
        criar_adaptador: Callable[[Persona], ProviderAdapter],
        fluxo: Callable[[Orquestrador], FluxoSpec],
    ) -> Orquestrador:
        if store.migrar_para_cerebro():
            store.commit("cerebro: migra adr/, notes/ e knowledgebase/ para o cérebro")
        fabrica = store.carregar_fabrica()
        eventos = EventBus()
        eventos.ouvir(LinhaDoTempo(store.runtime).gravar)
        telemetria = Telemetria.carregar(store.runtime)
        tokens = Tokens()
        worktrees = Worktrees(store.raiz)
        integracao = Integracao(worktrees)
        mailbox = Mailbox(store.runtime, existe=store.persona_existe)
        freios = Freios(teto_usd=fabrica.teto_gasto_usd)
        ociosidade = Ociosidade(store, mailbox, eventos)
        agendador_ref: list[Agendador] = []
        supervisor = SupervisorSessoes(
            store,
            criar_adaptador,
            tokens,
            url_mcp,
            telemetria,
            eventos,
            lambda u: agendador_ref[0].ao_ficar_ociosa(u),
            mailbox.entregar,
            lambda: freios.pausada or (freios.teto_usd is not None and telemetria.custo_total >= freios.teto_usd),
            ociosidade.rotulo,
        )
        eventos.ouvir(supervisor.anotar_tarefa)
        orcamento = Orcamento(store, telemetria, mailbox, eventos)
        eventos.ouvir(orcamento.ouvir)
        agendador = Agendador(store, mailbox, supervisor, freios, telemetria, eventos, orcamento)
        agendador_ref.append(agendador)
        mailbox.ao_entregar = agendador.ao_entregar
        orq = cls(store, eventos, telemetria, tokens, worktrees, integracao, mailbox, freios, supervisor, agendador)
        orq.intake = Intake(store, mailbox)
        orq.gates_em_curso = GatesEmCurso()
        eventos.ouvir(orq.gates_em_curso.ouvir)
        orq.ociosidade = ociosidade
        orq.orcamento = orcamento
        orq.notificador = Notificador(
            store.carregar_fabrica_commitada,
            eventos,
            lambda: telemetria.custo_total,
            lambda: {p.uuid: p.nome for p in store.listar_personas()},
        )
        eventos.ouvir(orq.notificador.ouvir)
        orq.fluxo = fluxo(orq)
        orq.ferramentas = FerramentasFabrica(
            store, worktrees, integracao, mailbox, orq.fluxo, eventos, encerrar_sessao=supervisor.encerrar
        )
        return orq

    def ao_vivo(self) -> AoVivo:
        """Estado que só existe com a fábrica no ar, para o panorama."""
        return AoVivo(self.freios.pausada, self.freios.motivo, self.telemetria.custo_total, self.telemetria.foto())

    def em_turno(self) -> frozenset[str]:
        """Personas no meio de um turno agora: contam como ativas no quadro."""
        return frozenset(uuid for uuid, e in self.telemetria.personas.items() if e.turno_desde is not None)

    def pausar(self, motivo: str = "pausada pelo usuário") -> None:
        self.freios.pausar(motivo)
        self.eventos.publicar("fabrica", pausada=True, motivo=motivo)

    def retomar(self) -> None:
        self.freios.retomar()
        self.eventos.publicar("fabrica", pausada=False)
        self.agendador.retomar_todas()

    async def parar(self) -> None:
        self.freios.pausar("parada")
        await self.supervisor.encerrar_todas()
