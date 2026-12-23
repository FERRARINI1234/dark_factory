from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.domain.models import NEGAR_PADRAO, Persona, Sandbox, StatusTarefa
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, SOFIA
from tests.support.git import commitar, pasta_de_trabalho
from tests.support.orquestracao import MontarCena, calado, demanda


async def sofia(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    f = orq.ferramentas
    if "Demanda" in msg:
        f.criar_spec(eu, "Parser", msg, "ler YAML", "testes passam")
        f.criar_tarefa(eu, "SPEC-001", "Ler YAML", "d", "testes", responsavel="Diego")
        f.delegar_tarefa(eu, "Diego", "Faça a T-01", "SPEC-001", "T-01")
    elif "concluiu T-01" in msg:
        await f.integrar_tarefa(eu, "SPEC-001", "T-01")
    return [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    f = orq.ferramentas
    if "Faça a T-01" in msg:
        pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-001", "T-01"))
        commitar(pasta, "parser.py", "def ler():\n    return {}\n")
        f.reportar_conclusao(eu, "SPEC-001", "T-01", "parser pronto")
    return [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


async def test_demanda_vira_tarefa_integrada(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    store = fabrica_clonada
    cena = montar_cena(store, {"Sofia": sofia, "Diego": diego, "Otto": calado})
    demanda(cena.orq, "Demanda: criar parser de YAML")
    await cena.esperar_quieto()
    t = store.obter_tarefa("SPEC-001", "T-01")
    assert t.status is StatusTarefa.DONE and t.commit
    assert len(cena.sessoes["Sofia"]) == 1 and len(cena.sessoes["Diego"]) == 1
    assert cena.orq.telemetria.custo_total == pytest.approx(0.001 * 4)
    assert list((store.runtime / "traces").glob("*.jsonl"))
    contexto = (store.runtime / "sessoes" / DIEGO / "contexto.md").read_text()
    assert "Você é **Diego**" in contexto and "Chefe: Sofia" in contexto


async def test_renovacao_de_contexto_por_handoff(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    async def gulosa(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if "registrar_handoff" in msg:
            orq.ferramentas.registrar_handoff(eu, "Estava no parser; faltam testes.")
            return []
        contexto = 110_000 if "Demanda" in msg else 2_000
        return [AdapterEvent("uso", tokens_in=1, tokens_out=1, contexto=contexto)]

    cena = montar_cena(fabrica_clonada, {"Sofia": gulosa, "Diego": calado, "Otto": calado})
    demanda(cena.orq, "Demanda: algo grande")
    await cena.esperar_quieto()
    assert len(cena.sessoes["Sofia"]) == 2
    nova = cena.sessoes["Sofia"][1]
    assert "Sessão renovada" in nova.recebidas[0]
    assert "faltam testes" in (fabrica_clonada.runtime / "sessoes" / SOFIA / "contexto.md").read_text()


async def test_pausada_nao_acorda_e_teto_pausa(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    cena = montar_cena(fabrica_clonada, {"Sofia": calado, "Diego": calado, "Otto": calado})
    orq = cena.orq
    orq.pausar()
    demanda(orq, "Demanda: x")
    await cena.esperar_ocioso()
    assert "Sofia" not in cena.sessoes
    orq.freios.teto_usd = 0.0015
    orq.retomar()
    await cena.esperar_quieto()
    assert len(cena.sessoes["Sofia"]) == 1
    demanda(orq, "Demanda: y")
    demanda(orq, "Demanda: z")
    await cena.esperar_quieto()
    assert orq.freios.pausada and "teto" in (orq.freios.motivo or "")


async def test_sessao_recebe_o_sandbox_commitado(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    store = fabrica
    assert store.carregar_fabrica().sandbox.negar == NEGAR_PADRAO
    store.salvar_fabrica(replace(store.carregar_fabrica(), sandbox=Sandbox(("rm",))))
    store.commit("sandbox")
    recebidas: list[SessaoSpec] = []

    async def diego(orq: object, eu: Persona, msg: str) -> list[AdapterEvent]:
        return []

    cena = montar_cena(store, {"Diego": diego})
    original = FakeAdapter.start

    async def start(self: FakeAdapter, spec: SessaoSpec, primeira_mensagem: str) -> None:
        recebidas.append(spec)
        await original(self, spec, primeira_mensagem)

    FakeAdapter.start = start  # type: ignore[method-assign]
    try:
        await cena.orq.supervisor.enviar(DIEGO, "oi")
        await cena.esperar_quieto()
    finally:
        FakeAdapter.start = original  # type: ignore[method-assign]
    assert recebidas[0].negar_comandos == ("rm",)
    assert cena.sessoes
