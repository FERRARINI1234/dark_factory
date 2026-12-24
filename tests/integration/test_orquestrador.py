"""Orquestrador com personas roteirizadas: quem acorda, quando, com que contexto e quanto custa."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.domain.models import NEGAR_PADRAO, Persona, Sandbox, StatusTarefa
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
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
        await f.reportar_conclusao(eu, "SPEC-001", "T-01", "parser pronto")
    return [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


async def test_demanda_vira_spec_e_tarefa_integrada_pelas_personas(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    """Sofia cria e delega; Diego commita e reporta; Sofia integra. 4 turnos de US$ 0,001 cada."""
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


async def test_contexto_cheio_renova_a_sessao_levando_o_handoff(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    """Acima do limite de contexto a fábrica pede `registrar_handoff`, encerra a sessão e abre outra com ele."""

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


async def test_fabrica_pausada_nao_acorda_ninguem(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    cena = montar_cena(fabrica_clonada, padrao=calado)
    cena.orq.pausar()
    demanda(cena.orq, "Demanda: x")
    await cena.esperar_ocioso()
    assert "Sofia" not in cena.sessoes


async def test_retomar_a_fabrica_entrega_o_que_chegou_durante_a_pausa(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    cena = montar_cena(fabrica_clonada, padrao=calado)
    cena.orq.pausar()
    demanda(cena.orq, "Demanda: x")
    await cena.esperar_ocioso()
    cena.orq.retomar()
    await cena.esperar_quieto()
    assert len(cena.sessoes["Sofia"]) == 1


async def test_gasto_acima_do_teto_pausa_a_fabrica(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    """Cada turno do FakeAdapter custa US$ 0,001: o 2º turno passa do teto de 0,0015 e a fábrica pausa."""
    cena = montar_cena(fabrica_clonada, padrao=calado)
    cena.orq.freios.teto_usd = 0.0015
    demanda(cena.orq, "Demanda: x")
    await cena.esperar_quieto()
    demanda(cena.orq, "Demanda: y")
    demanda(cena.orq, "Demanda: z")
    await cena.esperar_quieto()
    assert cena.orq.freios.pausada and "teto" in (cena.orq.freios.motivo or "")


async def test_sessao_abre_com_os_comandos_negados_do_factory_md_commitado(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    assert fabrica.carregar_fabrica().sandbox.negar == NEGAR_PADRAO
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), sandbox=Sandbox(("rm",))))
    fabrica.commit("sandbox")
    cena = montar_cena(fabrica, {"Diego": calado})
    await cena.orq.supervisor.enviar(DIEGO, "oi")
    await cena.esperar_quieto()
    assert cena.especificacao("Diego").negar_comandos == ("rm",)


async def test_memoria_acima_do_limite_vem_com_pedido_de_consolidar_no_handoff(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    store = fabrica_clonada
    store.salvar_fabrica(replace(store.carregar_fabrica(), limite_memoria_linhas=5))
    for i in range(6):
        store.acrescentar_memoria(SOFIA, f"aprendizado {i}")
    store.commit("memória grande")
    pedidos: list[str] = []

    async def gulosa(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if "registrar_handoff" in msg:
            pedidos.append(msg)
            orq.ferramentas.reescrever_memoria(eu, "## Aprendizados\n- tudo resumido numa linha\n")
            orq.ferramentas.registrar_handoff(eu, "ok")
            return []
        return [AdapterEvent("uso", tokens_in=1, tokens_out=1, contexto=110_000 if "Demanda" in msg else 2_000)]

    cena = montar_cena(store, {"Sofia": gulosa, "Diego": calado, "Otto": calado})
    demanda(cena.orq, "Demanda: algo grande")
    await cena.esperar_quieto()
    assert "consolide-a" in pedidos[0] and "reescrever_memoria" in pedidos[0]
    assert "tudo resumido numa linha" in store.ler_memoria(SOFIA) and "aprendizado 3" not in store.ler_memoria(SOFIA)


async def test_sessao_roda_na_pasta_da_persona_com_a_fronteira_da_fabrica(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    cena = montar_cena(fabrica, padrao=calado)
    demanda(cena.orq, "Demanda: x")
    await cena.esperar_quieto()
    spec = cena.especificacao("Sofia")
    assert spec.cwd == fabrica.raiz / "worktrees" / "sofia-aaaaaaaa"
    assert spec.fronteira is not None and spec.fronteira.nivel.value == "regras"
    assert fabrica.raiz / ".runtime" in spec.fronteira.negados
