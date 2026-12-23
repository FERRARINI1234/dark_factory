from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from dark_factory.catalog.agents import Catalogo
from dark_factory.domain.models import Persona
from dark_factory.mcp_server.server import Tokens
from dark_factory.orchestrator.context_guard import RETOMADA, GuardaContexto
from dark_factory.orchestrator.events import EventBus
from dark_factory.prompting.compose import ContextoSessao, compor_contexto
from dark_factory.providers.base import AdapterEvent, ProviderAdapter, SessaoSpec
from dark_factory.store import jsonl_io
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry import pricing
from dark_factory.telemetry.index import Telemetria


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
    ) -> None:
        self.store = store
        self.criar_adaptador = criar_adaptador
        self.tokens = tokens
        self.url_mcp = url_mcp.rstrip("/")
        self.telemetria = telemetria
        self.eventos = eventos
        self.ao_ficar_ociosa = ao_ficar_ociosa
        self.sessoes: dict[str, Sessao] = {}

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
            )
        )
        arq_contexto = dir_sessao / "contexto.md"
        arq_contexto.write_text(contexto, encoding="utf-8")
        cwd = self.store.raiz / "worktrees"
        cwd.mkdir(exist_ok=True)
        token = self.tokens.emitir(persona.uuid)
        servidores: dict[str, dict[str, Any]] = {
            nome: fabrica.mcps_disponiveis[nome] for nome in persona.mcps if nome in fabrica.mcps_disponiveis
        }
        servidores["dark-factory"] = {"type": "http", "url": f"{self.url_mcp}/{token}"}
        return SessaoSpec(persona.uuid, cwd, persona.modelo, arq_contexto, dir_sessao, servidores, retomar_id)

    async def _iniciar(self, persona: Persona, mensagem: str, handoff: str | None = None) -> Sessao:
        adaptador = self.criar_adaptador(persona)
        sessao = Sessao(persona, adaptador, renovada=handoff is not None)
        self.sessoes[persona.uuid] = sessao
        sessao.consumidor = asyncio.create_task(self._consumir(sessao))
        self._marcar_ocupada(sessao)
        await adaptador.start(self._especificacao(persona, handoff, None), mensagem)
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
        sessao = self.sessoes.get(uuid)
        if sessao is None:
            await self._iniciar(self.store.obter_persona(uuid), texto)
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
            self.sessoes.pop(uuid, None)
            estado.status = "ociosa"
            self.eventos.publicar("persona", persona=uuid, status="encerrada")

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
                "tokens_in": sessao.turno_in + sessao.turno_cache,
                "tokens_out": sessao.turno_out,
                "custo_usd": custo,
                "duracao_s": duracao,
                "contexto": sessao.contexto,
                "erro": bool(ev.dados.get("erro")),
            }
        )
        sessao.turno_in = sessao.turno_out = sessao.turno_cache = 0
        sessao.turnos += 1
        sessao.ocupada = False
        estado = self.telemetria.personas[persona.uuid]
        estado.status, estado.turno_desde = "ociosa", None
        self.eventos.publicar("persona", persona=persona.uuid, status="ociosa", custo_usd=estado.custo_usd)

        guarda = self._guarda()
        if sessao.fase is Fase.PEDIU_HANDOFF:
            await self._renovar(sessao)
        elif self._pode_renovar(sessao) and guarda.precisa_renovar(sessao.contexto, persona.janela_contexto_max):
            sessao.fase = Fase.PEDIU_HANDOFF
            self._marcar_ocupada(sessao)
            await sessao.adaptador.send(guarda.pedido(sessao.contexto, persona.janela_contexto_max))
        else:
            self.ao_ficar_ociosa(persona.uuid)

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
