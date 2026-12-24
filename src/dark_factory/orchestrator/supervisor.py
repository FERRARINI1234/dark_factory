from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from dark_factory.catalog.agents import Catalogo
from dark_factory.domain.models import Mensagem, Persona, TipoMensagem, nome_do_worktree
from dark_factory.mcp_server.server import Tokens
from dark_factory.orchestrator.context_guard import RETOMADA, GuardaContexto
from dark_factory.orchestrator.events import EventBus, Evento
from dark_factory.orchestrator.retry import PoliticaDeRetry
from dark_factory.orchestrator.session_state import EstadoSessoes
from dark_factory.prompting.compose import ContextoSessao, compor_contexto
from dark_factory.providers.base import AdapterEvent, ProviderAdapter, SessaoSpec
from dark_factory.providers.isolamento import Nivel, fronteira, nivel_efetivo, temporario_de
from dark_factory.store import jsonl_io
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry import pricing
from dark_factory.telemetry.index import Telemetria

REMETENTE = "dark_factory"
AVISO_QUEDA = "[dark_factory] Sua sessão caiu e foi retomada. Continue de onde parou."
AVISO_DESTRAVADA = "[dark_factory] O dono da fábrica destravou você. Continue de onde parou."
PEDIDO_STATUS = (
    "[dark_factory] Seu turno passou do tempo limite. Pare o que estiver fazendo e responda em uma frase: "
    "em que ponto está e o que falta."
)


class Fase(Enum):
    NORMAL = "normal"
    PEDIU_HANDOFF = "pediu_handoff"


@dataclass
class Sessao:
    persona: Persona
    adaptador: ProviderAdapter
    ocupada: bool = False
    fase: Fase = Fase.NORMAL
    contexto: int = 0
    turnos: int = 0
    renovada: bool = False
    turno_in: int = 0
    turno_out: int = 0
    turno_cache: int = 0
    turno_desde: datetime | None = None
    alertada_em: datetime | None = None
    consumidor: asyncio.Task[None] | None = field(default=None, repr=False)


class SupervisorSessoes:
    """Ciclo de vida da sessão de cada persona: inicia, entrega turnos, interrompe, renova e encerra.
    Converte os eventos do provedor em telemetria e eventos da UI."""

    def __init__(
        self,
        store: FactoryStore,
        criar_adaptador: Callable[[Persona], ProviderAdapter],
        tokens: Tokens,
        url_mcp: str,
        telemetria: Telemetria,
        eventos: EventBus,
        ao_ficar_ociosa: Callable[[str], None],
        avisar: Callable[[Mensagem], None] | None = None,
        pausada: Callable[[], bool] = lambda: False,
        rotulo_ocioso: Callable[[str], str] = lambda _uuid: "ociosa",
    ) -> None:
        self.store = store
        self.criar_adaptador = criar_adaptador
        self.tokens = tokens
        self.url_mcp = url_mcp.rstrip("/")
        self.telemetria = telemetria
        self.eventos = eventos
        self.ao_ficar_ociosa = ao_ficar_ociosa
        self.avisar = avisar
        self.pausada = pausada
        self.rotulo_ocioso = rotulo_ocioso
        self.tarefa_corrente: dict[str, tuple[str, str]] = {}
        """Persona → (spec, tarefa) iniciada por último: vai nos spans, para as métricas por tarefa."""
        """Estado de quem acabou o turno: `ociosa` (tem tarefa) ou `aguardando_ordens` (sem tarefa)."""
        self.sessoes: dict[str, Sessao] = {}
        self.estados = EstadoSessoes(store.runtime)
        self._retomadas: set[asyncio.Task[None]] = set()
        self.retomadas_pendentes: set[str] = set()
        """Personas com retomada agendada (call_later) que ainda não disparou."""
        self._reabrir: set[str] = set()
        for uuid in self.estados.travadas():
            self.telemetria.personas[uuid].status = "travada"

    def travada(self, uuid: str) -> bool:
        return self.estados.ler(uuid).travada

    def marcar_para_retomar(self, uuid: str) -> None:
        """A próxima sessão desta persona retoma a anterior (sessao_id) em vez de começar do zero."""
        if self.estados.ler(uuid).sessao_id:
            self._reabrir.add(uuid)

    def ocupada(self, uuid: str) -> bool:
        s = self.sessoes.get(uuid)
        return bool(s and s.ocupada)

    @property
    def quantidade_ocupadas(self) -> int:
        return sum(1 for s in self.sessoes.values() if s.ocupada)

    def _guarda(self) -> GuardaContexto:
        return GuardaContexto(self.store.carregar_fabrica().compactacao_pct)

    def _especificacao(self, persona: Persona, handoff: str | None, retomar_id: str | None) -> SessaoSpec:
        fabrica = self.store.carregar_fabrica()
        dir_sessao = self.store.runtime / "sessoes" / persona.uuid
        dir_sessao.mkdir(parents=True, exist_ok=True)
        contexto = compor_contexto(
            ContextoSessao(
                persona=persona,
                agente=Catalogo(fabrica).resolver(persona.agente_base),
                memoria=self.store.ler_memoria(persona.uuid),
                chefe=self.store.obter_persona(persona.superior) if persona.superior else None,
                subordinados=tuple(p for p in self.store.listar_personas() if p.superior == persona.uuid and p.ativo),
                handoff=handoff,
                mapa=self.store.ler_mapa(),
            )
        )
        arq_contexto = dir_sessao / "contexto.md"
        arq_contexto.write_text(contexto, encoding="utf-8")
        cwd = self.store.raiz / "worktrees" / nome_do_worktree(persona)
        cwd.mkdir(parents=True, exist_ok=True)
        temporario = temporario_de(persona.uuid)
        commitada = self.store.carregar_fabrica_commitada()
        limites = fronteira(
            nivel_efetivo(Nivel(commitada.isolamento), persona.provedor.value),
            self.store.raiz,
            cwd,
            temporario,
            commitada.sandbox.leitura_negada,
        )
        token = self.tokens.emitir(persona.uuid)
        servidores: dict[str, dict[str, Any]] = {
            nome: fabrica.mcps_disponiveis[nome] for nome in persona.mcps if nome in fabrica.mcps_disponiveis
        }
        servidores["dark-factory"] = {"type": "http", "url": f"{self.url_mcp}/{token}"}
        return SessaoSpec(
            persona.uuid,
            cwd,
            persona.modelo,
            arq_contexto,
            dir_sessao,
            servidores,
            retomar_id,
            commitada.sandbox.negar,
            limites,
        )

    async def _iniciar(
        self, persona: Persona, mensagem: str, handoff: str | None = None, retomar_id: str | None = None
    ) -> Sessao:
        adaptador = self.criar_adaptador(persona)
        sessao = Sessao(persona, adaptador, renovada=handoff is not None)
        self.sessoes[persona.uuid] = sessao
        sessao.consumidor = asyncio.create_task(self._consumir(sessao))
        self._marcar_ocupada(sessao)
        await adaptador.start(self._especificacao(persona, handoff, retomar_id), mensagem)
        return sessao

    def _marcar_ocupada(self, sessao: Sessao) -> None:
        sessao.ocupada = True
        sessao.turno_desde = datetime.now().astimezone()
        estado = self.telemetria.personas[sessao.persona.uuid]
        estado.status, estado.turno_desde = "trabalhando", sessao.turno_desde
        self.eventos.publicar("persona", persona=sessao.persona.uuid, status="trabalhando")

    def _conversa(self, uuid: str, papel: str, texto: str) -> None:
        jsonl_io.acrescentar(
            self.store.runtime / "sessoes" / uuid / "conversa.jsonl",
            {"papel": papel, "texto": texto, "em": datetime.now().astimezone().isoformat()},
        )

    def conversa(self, uuid: str) -> list[dict[str, str]]:
        return list(jsonl_io.ler(self.store.runtime / "sessoes" / uuid / "conversa.jsonl"))

    async def enviar(self, uuid: str, texto: str, urgente: bool = False) -> None:
        self._conversa(uuid, "entrada", texto)
        self.estados.atualizar(uuid, ultima_entrada=texto, em_turno=True)
        sessao = self.sessoes.get(uuid)
        if sessao is None:
            retomar_id = self.estados.ler(uuid).sessao_id if uuid in self._reabrir else None
            self._reabrir.discard(uuid)
            await self._iniciar(self.store.obter_persona(uuid), texto, retomar_id=retomar_id)
            return
        if sessao.ocupada and urgente:
            await sessao.adaptador.interrupt(texto)
            return
        self._marcar_ocupada(sessao)
        await sessao.adaptador.send(texto)

    async def _consumir(self, sessao: Sessao) -> None:
        async for ev in sessao.adaptador.eventos():
            await self._tratar(sessao, ev)

    async def _tratar(self, sessao: Sessao, ev: AdapterEvent) -> None:
        uuid = sessao.persona.uuid
        estado = self.telemetria.personas[uuid]
        if ev.tipo == "sessao":
            estado.sessao_id = ev.dados.get("sessao_id")
            if estado.sessao_id:
                self.estados.atualizar(uuid, sessao_id=estado.sessao_id)
        elif ev.tipo == "uso":
            sessao.turno_in += ev.tokens_in
            sessao.turno_out += ev.tokens_out
            sessao.turno_cache = max(sessao.turno_cache, ev.tokens_cache)
            if ev.contexto is not None:
                sessao.contexto = estado.contexto = ev.contexto
        elif ev.tipo in ("texto", "ferramenta", "erro"):
            if ev.tipo == "texto":
                self._conversa(uuid, "persona", str(ev.dados.get("texto", "")))
            elif ev.tipo == "ferramenta":
                self._conversa(uuid, "ferramenta", str(ev.dados.get("nome", "")))
            self.eventos.publicar("trace", persona=uuid, evento=ev.tipo, dados=ev.dados)
        elif ev.tipo == "fim_turno":
            await self._fim_de_turno(sessao, ev)
        elif ev.tipo == "encerrada":
            if self.sessoes.get(uuid) is sessao:
                self.sessoes.pop(uuid)
            self.tokens.revogar_da_persona(uuid)
            if ev.dados.get("inesperada"):
                self._agendar_retomada(uuid, ev.dados.get("codigo"))
            else:
                estado.status = self.rotulo_ocioso(uuid)
                self.eventos.publicar("persona", persona=uuid, status="encerrada")

    # ---------- queda do provedor, travamento e retomada ----------
    def _agendar_retomada(self, uuid: str, codigo: object) -> None:
        tentativa = self.estados.ler(uuid).tentativas + 1
        atraso = PoliticaDeRetry(self.store.carregar_fabrica().retries_provedor).proximo(tentativa)
        if atraso is None:
            self._marcar_travada(uuid, f"o provedor caiu {tentativa - 1} vezes seguidas (último código {codigo})")
            return
        self.estados.atualizar(uuid, tentativas=tentativa)
        self.telemetria.personas[uuid].status = "retomando"
        self.eventos.publicar("persona", persona=uuid, status="retomando", tentativa=tentativa, atraso_s=atraso)
        self.retomadas_pendentes.add(uuid)
        asyncio.get_running_loop().call_later(atraso, self._disparar_retomada, uuid)

    def _disparar_retomada(self, uuid: str) -> None:
        self.retomadas_pendentes.discard(uuid)
        tarefa = asyncio.get_running_loop().create_task(self._retomar(uuid, AVISO_QUEDA))
        self._retomadas.add(tarefa)
        tarefa.add_done_callback(self._retomadas.discard)

    async def _retomar(self, uuid: str, aviso: str) -> None:
        if uuid in self.sessoes:
            return
        estado = self.estados.ler(uuid)
        mensagem = (
            aviso if not estado.ultima_entrada else f"{aviso}\n\nSua última entrada foi:\n\n{estado.ultima_entrada}"
        )
        if self.pausada():
            self._adiar_retomada(uuid, mensagem)
            return
        try:
            await self._iniciar(self.store.obter_persona(uuid), mensagem, retomar_id=estado.sessao_id)
        except Exception as exc:  # o provedor nem subiu: conta como mais uma queda
            self.eventos.publicar("trace", persona=uuid, evento="erro", dados={"stderr": repr(exc)})
            self.sessoes.pop(uuid, None)
            self._agendar_retomada(uuid, repr(exc))

    def _adiar_retomada(self, uuid: str, mensagem: str) -> None:
        """Fábrica pausada (ou no teto): não abre sessão, que gastaria. A retomada vira mensagem na caixa da
        persona, e o agendador a acorda, retomando a mesma sessão, quando a fábrica voltar."""
        self.marcar_para_retomar(uuid)
        status = self.telemetria.personas[uuid].status = self.rotulo_ocioso(uuid)
        self.eventos.publicar("persona", persona=uuid, status=status, retomada="adiada pela pausa")
        if self.avisar:
            self.avisar(
                Mensagem(
                    id=str(uuid4()),
                    de=REMETENTE,
                    para=uuid,
                    tipo=TipoMensagem.SISTEMA,
                    texto=mensagem,
                    criada_em=datetime.now().astimezone(),
                )
            )

    async def travar(self, uuid: str, motivo: str) -> None:
        """Encerra a sessão e deixa a persona travada até o dono retomá-la."""
        await self.encerrar(uuid)
        self._marcar_travada(uuid, motivo)

    def _marcar_travada(self, uuid: str, motivo: str) -> None:
        self.estados.atualizar(uuid, travada=True, motivo=motivo, tentativas=0)
        estado = self.telemetria.personas[uuid]
        estado.status, estado.turno_desde = "travada", None
        self.eventos.publicar("persona", persona=uuid, status="travada", motivo=motivo)
        if uuid in self.tarefa_corrente:
            spec, tarefa = self.tarefa_corrente[uuid]
            self.eventos.publicar("travamento", spec=spec, tarefa=tarefa, persona=uuid, motivo=motivo)
        persona = self.store.obter_persona(uuid)
        if self.avisar and persona.superior:
            self.avisar(
                Mensagem(
                    id=str(uuid4()),
                    de=REMETENTE,
                    para=persona.superior,
                    tipo=TipoMensagem.SISTEMA,
                    texto=f"{persona.nome} travou: {motivo}. O dono da fábrica precisa retomá-la; "
                    "redistribua o trabalho urgente se não puder esperar.",
                    criada_em=datetime.now().astimezone(),
                )
            )
        self.ao_ficar_ociosa(uuid)

    async def retomar_persona(self, uuid: str) -> None:
        """Destrava a persona e retoma a sessão pelo sessao_id, com a última entrada."""
        self.estados.atualizar(uuid, travada=False, motivo=None, tentativas=0)
        status = self.telemetria.personas[uuid].status = self.rotulo_ocioso(uuid)
        self.eventos.publicar("persona", persona=uuid, status=status)
        await self.encerrar(uuid)
        if self.estados.ler(uuid).ultima_entrada:
            await self._retomar(uuid, AVISO_DESTRAVADA)
        else:
            self.ao_ficar_ociosa(uuid)

    def anotar_tarefa(self, evento: Evento) -> None:
        """Ouvinte do barramento: a tarefa que a persona iniciou passa a ser a corrente dela."""
        if evento.tipo == "tarefa" and evento.dados.get("acao") == "iniciada" and evento.dados.get("responsavel"):
            self.tarefa_corrente[evento.dados["responsavel"]] = (evento.dados["spec"], evento.dados["tarefa"])

    async def verificar_turnos(self, agora: datetime) -> None:
        """Watchdog: turno acima do tempo recebe um pedido de status; sem resposta no mesmo tempo, trava."""
        limite = self.store.carregar_fabrica().timeout_turno_s
        for uuid, sessao in list(self.sessoes.items()):
            if not sessao.ocupada or sessao.turno_desde is None:
                continue
            if sessao.alertada_em is None and (agora - sessao.turno_desde).total_seconds() > limite:
                sessao.alertada_em = agora
                self.eventos.publicar("persona", persona=uuid, status="alertada")
                await sessao.adaptador.interrupt(PEDIDO_STATUS)
            elif sessao.alertada_em is not None and (agora - sessao.alertada_em).total_seconds() > limite:
                await self.travar(uuid, f"turno sem resposta por mais de {2 * limite} s")

    async def _fim_de_turno(self, sessao: Sessao, ev: AdapterEvent) -> None:
        persona = sessao.persona
        fabrica = self.store.carregar_fabrica()
        custo = ev.custo_usd
        if custo is None:
            custo = pricing.estimar(
                persona.modelo, sessao.turno_in, sessao.turno_out, sessao.turno_cache, fabrica.precos_usd_por_mtok
            )
        duracao = (datetime.now().astimezone() - sessao.turno_desde).total_seconds() if sessao.turno_desde else 0.0
        self.telemetria.registrar_span(
            {
                "persona": persona.uuid,
                "tipo": "turno",
                "modelo": persona.modelo,
                "provedor": persona.provedor.value,
                **dict(zip(("spec", "tarefa"), self.tarefa_corrente.get(persona.uuid, ()), strict=False)),
                "tokens_in": sessao.turno_in + sessao.turno_cache,
                "tokens_out": sessao.turno_out,
                "custo_usd": custo,
                "duracao_s": duracao,
                "contexto": sessao.contexto,
                "erro": bool(ev.dados.get("erro")),
            }
        )
        sessao.turno_in = sessao.turno_out = sessao.turno_cache = 0
        sessao.alertada_em = None
        self.estados.atualizar(persona.uuid, tentativas=0, em_turno=False)
        sessao.turnos += 1
        sessao.ocupada = False
        estado = self.telemetria.personas[persona.uuid]
        estado.status, estado.turno_desde = self.rotulo_ocioso(persona.uuid), None
        self.eventos.publicar("persona", persona=persona.uuid, status=estado.status, custo_usd=estado.custo_usd)

        guarda = self._guarda()
        if sessao.fase is Fase.PEDIU_HANDOFF:
            await self._renovar(sessao)
        elif self._pode_renovar(sessao) and guarda.precisa_renovar(sessao.contexto, persona.janela_contexto_max):
            sessao.fase = Fase.PEDIU_HANDOFF
            self._marcar_ocupada(sessao)
            pedido = guarda.pedido(sessao.contexto, persona.janela_contexto_max) + self._pedido_de_consolidacao(persona)
            await sessao.adaptador.send(pedido)
        else:
            self.ao_ficar_ociosa(persona.uuid)

    def _pedido_de_consolidacao(self, persona: Persona) -> str:
        """Memória acima do limite da fábrica: o handoff vem com o pedido de consolidá-la."""
        linhas = len(self.store.ler_memoria(persona.uuid).splitlines())
        limite = self.store.carregar_fabrica().limite_memoria_linhas
        if linhas <= limite:
            return ""
        return (
            f"\n\nSua memória tem {linhas} linhas (limite {limite}). Antes do handoff, consolide-a: o que vale para "
            "toda a equipe vai para o cérebro (cerebro_registrar); depois, reescrever_memoria com a versão enxuta."
        )

    @staticmethod
    def _pode_renovar(sessao: Sessao) -> bool:
        """O 1º turno de uma sessão recém-renovada não pede outro handoff: evita renovação em laço."""
        return not (sessao.renovada and sessao.turnos == 1)

    async def _renovar(self, sessao: Sessao) -> None:
        uuid = sessao.persona.uuid
        arq = self.store.runtime / "sessoes" / uuid / "handoff.md"
        handoff = arq.read_text(encoding="utf-8") if arq.exists() else "(a sessão anterior não deixou handoff)"
        await self.encerrar(uuid)
        self.eventos.publicar("persona", persona=uuid, status="renovada")
        await self._iniciar(self.store.obter_persona(uuid), RETOMADA, handoff=handoff)

    async def encerrar(self, uuid: str) -> None:
        sessao = self.sessoes.pop(uuid, None)
        self.tokens.revogar_da_persona(uuid)
        if sessao is None:
            return
        await sessao.adaptador.stop()
        if sessao.consumidor and sessao.consumidor is not asyncio.current_task():
            sessao.consumidor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sessao.consumidor

    async def encerrar_todas(self) -> None:
        for uuid in list(self.sessoes):
            await self.encerrar(uuid)
