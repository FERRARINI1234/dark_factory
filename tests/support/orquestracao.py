"""Orquestrador de verdade com personas roteirizadas pelo `FakeAdapter`, sem nenhum LLM.

Um roteiro é uma função `async (orq, eu, mensagem) -> eventos` que roda a cada turno da persona. Ele pode
chamar as ferramentas da fábrica (`orq.ferramentas`) como um agente faria e devolve os eventos do turno.

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if "Faça a T-01" in msg:
            ...  # iniciar_tarefa, commitar, reportar_conclusao
        return USO

    cena = montar_cena(fabrica_clonada, {"Sofia": sofia, "Diego": diego})   # fixtures do conftest
    demanda(cena.orq, "Demanda: parser")
    await cena.esperar_quieto()

O `FakeAdapter` transforma exceção do roteiro em evento `erro`, e o teste só perceberia por timeout. A `Cena`
guarda essas exceções e as relança na espera, com a causa original.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from dark_factory.domain.models import Mensagem, Persona, TipoMensagem
from dark_factory.host_svc import escolher_host
from dark_factory.mcp_server.tools import FluxoSpec
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.spec_flow import FluxoDeSpec
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora
from tests.support.dubles import FluxoNulo
from tests.support.equipe import SOFIA

Roteiro = Callable[[Orquestrador, Persona, str], Awaitable[list[AdapterEvent]]]
CriarFluxo = Callable[[Orquestrador], FluxoSpec]

URL_MCP_FICTICIA = "http://127.0.0.1:1/mcp"
"""As personas roteirizadas chamam as ferramentas em processo; o MCP por HTTP nunca é usado."""

USO = [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]
"""Eventos de um turno barato e com pouco contexto."""

PRAZO_S = 10.0


async def calado(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    """Roteiro que termina o turno sem fazer nada."""
    return []


async def responde_ok(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    """Roteiro que só responde "ok" no chat."""
    return [AdapterEvent("texto", {"texto": "ok"})]


async def eco(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    """Roteiro que responde "<nome> recebeu" no chat."""
    return [AdapterEvent("texto", {"texto": f"{eu.nome} recebeu"})]


def fluxo_nulo(orq: Orquestrador) -> FluxoSpec:
    """Sem PR nem merge: para testar o orquestrador sem o ciclo de spec."""
    return FluxoNulo()


def fluxo_real(orq: Orquestrador) -> FluxoSpec:
    """O `FluxoDeSpec` de produção, com o host escolhido pela fábrica (local, nos testes)."""
    return FluxoDeSpec(
        orq.store,
        orq.worktrees,
        escolher_host(orq.store.carregar_fabrica()),
        orq.mailbox,
        orq.eventos,
        orq.integracao,
    )


class RoteiroFalhou(AssertionError):
    """Um roteiro levantou exceção durante o turno; a causa vem em `__cause__`."""


@dataclass
class Cena:
    """Um orquestrador montado com roteiros e o que aconteceu com as sessões dele."""

    orq: Orquestrador
    sessoes: dict[str, list[FakeAdapter]] = field(default_factory=dict)
    """Adaptadores criados por nome de persona, na ordem; uma persona renovada ou retomada ganha outro."""
    erros: list[Exception] = field(default_factory=list)

    def especificacao(self, nome: str) -> SessaoSpec:
        """A `SessaoSpec` com que a sessão mais recente de `nome` foi aberta (cwd, MCPs, comandos negados...)."""
        spec = self.sessoes[nome][-1]._spec
        assert spec is not None, f"a sessão de {nome} não foi iniciada"
        return spec

    def verificar_roteiros(self) -> None:
        if self.erros:
            raise RoteiroFalhou(f"um roteiro falhou: {self.erros[0]!r}") from self.erros[0]

    async def esperar_ocioso(self, prazo: float = PRAZO_S) -> None:
        """Espera o agendador e todas as sessões pararem, mesmo com mensagens ainda na caixa.

        Use quando nada deve acordar (fábrica pausada, persona travada) para afirmar o que não aconteceu.
        """
        await _estavel(self, lambda: not self.orq.agendador.em_andamento, prazo)

    async def esperar_quieto(self, prazo: float = PRAZO_S) -> None:
        """Espera o agendador e as sessões pararem e todas as caixas de entrada esvaziarem."""

        def quieto() -> bool:
            pendente = any(self.orq.mailbox.pendentes(p.uuid) for p in self.orq.store.listar_personas())
            return not (self.orq.agendador.em_andamento or pendente)

        await _estavel(self, quieto, prazo)

    async def ate(self, condicao: Callable[[], bool], prazo: float = 15.0) -> None:
        """Espera `condicao()` ficar verdadeira; `NaoEncontrado` conta como "ainda não"."""
        fim = time.monotonic() + prazo
        while not _avaliar(condicao):
            self.verificar_roteiros()
            if time.monotonic() > fim:
                raise TimeoutError("a condição não chegou no prazo")
            await asyncio.sleep(0.02)
        self.verificar_roteiros()


async def _estavel(cena: Cena, condicao: Callable[[], bool], prazo: float) -> None:
    """`condicao` verdadeira em 5 verificações seguidas (cerca de 100 ms).

    A janela cobre o que o agendador ainda não enxerga: retomadas agendadas com `call_later` (os testes usam
    atrasos de 10 ms) e respostas a turnos que acabaram de terminar.
    """
    fim = asyncio.get_running_loop().time() + prazo
    estavel = 0
    while estavel < 5:
        cena.verificar_roteiros()
        if asyncio.get_running_loop().time() > fim:
            raise TimeoutError("o orquestrador não sossegou no prazo")
        estavel = estavel + 1 if condicao() else 0
        await asyncio.sleep(0.02)
    cena.verificar_roteiros()


def _avaliar(condicao: Callable[[], bool]) -> bool:
    try:
        return condicao()
    except NaoEncontrado:
        return False


def montar(
    store: FactoryStore,
    roteiros: Mapping[str, Roteiro],
    *,
    padrao: Roteiro | None = None,
    fluxo: CriarFluxo = fluxo_nulo,
) -> Cena:
    """Monta o orquestrador de produção com um `FakeAdapter` por sessão, guiado por `roteiros[nome]`.

    Persona sem roteiro usa `padrao`; sem `padrao`, acordá-la é erro do teste (sai em `Cena.erros`).
    Prefira o fixture `montar_cena`, que encerra os orquestradores no fim do teste.
    """
    cena: Cena

    def criar(persona: Persona) -> FakeAdapter:
        async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
            escolhido = roteiros.get(persona.nome, padrao)
            try:
                if escolhido is None:
                    raise KeyError(f"{persona.nome} acordou, mas o teste não deu um roteiro a ela")
                return await escolhido(cena.orq, persona, msg)
            except Exception as exc:
                cena.erros.append(exc)
                raise

        adaptador = FakeAdapter(roteiro)
        cena.sessoes.setdefault(persona.nome, []).append(adaptador)
        return adaptador

    cena = Cena(Orquestrador.montar(store, URL_MCP_FICTICIA, criar, fluxo))
    return cena


class MontarCena(Protocol):
    """Assinatura do fixture `montar_cena` (a mesma de `montar`)."""

    def __call__(
        self,
        store: FactoryStore,
        roteiros: Mapping[str, Roteiro] | None = None,
        *,
        padrao: Roteiro | None = None,
        fluxo: CriarFluxo = fluxo_nulo,
    ) -> Cena: ...


def demanda(orq: Orquestrador, texto: str) -> None:
    """O usuário entrega uma demanda à supervisora (Sofia)."""
    mensagem_para(orq, SOFIA, texto, tipo=TipoMensagem.SISTEMA)


def mensagem_para(
    orq: Orquestrador,
    destino: str,
    texto: str,
    *,
    de: str = "usuario",
    tipo: TipoMensagem = TipoMensagem.MENSAGEM,
    spec: str | None = None,
) -> None:
    """Entrega uma mensagem na caixa de `destino`; o agendador acorda a persona."""
    orq.mailbox.entregar(
        Mensagem(id=str(uuid.uuid4()), de=de, para=destino, tipo=tipo, texto=texto, criada_em=agora(), spec=spec)
    )
