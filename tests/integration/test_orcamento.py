"""Teto de gasto por spec: a spec que atinge o teto para, e a outra continua; liberar devolve as mensagens."""

from __future__ import annotations

from dataclasses import replace

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import Persona
from dark_factory.orchestrator.orcamento import OrcamentoInvalido
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, SOFIA
from tests.support.orquestracao import USO, MontarCena, calado, mensagem_para


async def test_uma_spec_bloqueia_e_a_outra_continua(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), teto_por_spec_usd=1.0))
    fabrica.commit("teto por spec")
    recebidas: list[str] = []

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        recebidas.append(msg)
        return USO

    cena = montar_cena(fabrica, {"Diego": diego}, padrao=calado)
    sofia = fabrica.obter_persona(SOFIA)
    for titulo in ("Cara", "Barata"):
        cena.orq.ferramentas.criar_spec(sofia, titulo, "d", "o", "p")
    cena.orq.telemetria.registrar_span({"persona": DIEGO, "spec": "SPEC-001", "custo_usd": 1.2})

    assert cena.orq.orcamento.verificar() == ["SPEC-001"]
    assert fabrica.obter_spec("SPEC-001").bloqueada_orcamento
    assert not fabrica.obter_spec("SPEC-002").bloqueada_orcamento

    mensagem_para(cena.orq, DIEGO, "continue a cara", spec="SPEC-001")
    mensagem_para(cena.orq, DIEGO, "continue a barata", spec="SPEC-002")
    await cena.esperar_quieto()
    assert any("continue a barata" in m for m in recebidas)
    assert not any("continue a cara" in m for m in recebidas)

    with pytest.raises(OrcamentoInvalido, match="positivo"):
        cena.orq.orcamento.liberar("SPEC-001", 0)
    assert cena.orq.orcamento.liberar("SPEC-001", 5) == 6.0
    await cena.esperar_quieto()
    assert not fabrica.obter_spec("SPEC-001").bloqueada_orcamento
    assert any("continue a cara" in m for m in recebidas)


async def test_liberar_pela_cli_com_a_fabrica_fora_do_ar(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), teto_por_spec_usd=1.0))
    fabrica.commit("teto por spec")
    orq = montar_cena(fabrica, padrao=calado).orq
    orq.ferramentas.criar_spec(fabrica.obter_persona(SOFIA), "Cara", "d", "o", "p")
    orq.telemetria.registrar_span({"persona": DIEGO, "spec": "SPEC-001", "custo_usd": 3.0})
    orq.orcamento.verificar()

    r = CliRunner().invoke(app, ["spec", "liberar", "spec-001", "--mais", "1", "-f", str(fabrica.raiz)])
    assert r.exit_code == 0 and "continua bloqueada" in r.output
    r = CliRunner().invoke(app, ["spec", "liberar", "SPEC-001", "--mais", "5", "-f", str(fabrica.raiz)])
    assert r.exit_code == 0 and "teto agora US$ 7.00; liberada" in r.output
    assert "BLOQUEADA" not in CliRunner().invoke(app, ["status", "-f", str(fabrica.raiz)]).output


async def test_turno_com_custo_bloqueia_a_spec_sem_chamada_manual(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), teto_por_spec_usd=0.0005))
    fabrica.commit("teto por spec")

    cena = montar_cena(fabrica, padrao=calado)  # cada turno do dublê custa US$ 0,001, acima do teto
    cena.orq.ferramentas.criar_spec(fabrica.obter_persona(SOFIA), "Cara", "d", "o", "p")
    cena.orq.supervisor.tarefa_corrente[DIEGO] = ("SPEC-001", "T-01")  # o custo vai para a tarefa em mãos
    mensagem_para(cena.orq, DIEGO, "comece", spec="SPEC-001")
    await cena.esperar_quieto()

    assert fabrica.obter_spec("SPEC-001").bloqueada_orcamento


async def test_liberar_devolve_as_retidas_na_ordem_de_chegada(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), teto_por_spec_usd=1.0))
    fabrica.commit("teto por spec")
    recebidas: list[str] = []

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        recebidas.append(msg)
        return USO

    cena = montar_cena(fabrica, {"Diego": diego}, padrao=calado)
    cena.orq.ferramentas.criar_spec(fabrica.obter_persona(SOFIA), "Cara", "d", "o", "p")
    cena.orq.telemetria.registrar_span({"persona": DIEGO, "spec": "SPEC-001", "custo_usd": 1.2})
    cena.orq.orcamento.verificar()
    for texto in ("a1", "a2", "a3"):
        mensagem_para(cena.orq, DIEGO, texto, spec="SPEC-001")
        await cena.esperar_quieto()
    assert recebidas == []

    cena.orq.orcamento.liberar("SPEC-001", 5)
    await cena.esperar_quieto()

    juntas = "\n".join(recebidas)
    posicoes = [juntas.find(t) for t in ("a1", "a2", "a3")]
    assert -1 not in posicoes and posicoes == sorted(posicoes)
