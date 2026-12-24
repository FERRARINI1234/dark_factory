"""Persona sem tarefa aguarda ordens; passado o limite, o chefe é avisado uma vez e pode dispensá-la."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from dark_factory.domain.models import Persona
from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.ociosidade import AGUARDANDO
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, OTTO, RAFA, SOFIA, persona
from tests.support.orquestracao import Cena, MontarCena, eco

INICIO = datetime(2026, 12, 24, 9, 0).astimezone()


@pytest.fixture
def cena(fabrica: FactoryStore, montar_cena: MontarCena) -> Cena:
    """Equipe padrão mais Rafa, que responde a Diego (para testar a dispensa fora da subárvore)."""
    fabrica.salvar_persona(persona("Rafa", RAFA, DIEGO))
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), ociosidade_max_h=4))
    fabrica.commit("rafa")
    return montar_cena(fabrica, padrao=eco)


def _sofia(orq: Orquestrador) -> Persona:
    return orq.store.obter_persona(SOFIA)


def _tarefa_para(orq: Orquestrador, responsavel: str) -> tuple[str, str]:
    orq.ferramentas.criar_spec(_sofia(orq), "Parser", "demanda", "objetivo", "pronto")
    spec_id = orq.store.listar_specs()[-1].id
    orq.ferramentas.criar_tarefa(_sofia(orq), spec_id, "parser", "faça", "pronto", responsavel=responsavel)
    return spec_id, orq.store.listar_tarefas(spec_id)[-1].id


async def test_sem_tarefa_a_persona_aguarda_ordens_e_com_tarefa_fica_ociosa(cena: Cena) -> None:
    orq = cena.orq
    assert orq.ociosidade.rotulo(DIEGO) == AGUARDANDO
    _tarefa_para(orq, "Diego")
    assert orq.ociosidade.rotulo(DIEGO) == "ociosa"


async def test_chefe_e_avisado_uma_vez_so_depois_do_limite(cena: Cena) -> None:
    orq = cena.orq
    assert orq.ociosidade.verificar(INICIO) == []
    assert orq.ociosidade.verificar(INICIO + timedelta(hours=3, minutes=59)) == []
    assert set(orq.ociosidade.verificar(INICIO + timedelta(hours=4))) == {DIEGO, RAFA}
    assert orq.ociosidade.verificar(INICIO + timedelta(hours=9)) == []
    avisos = [m.texto for m in orq.mailbox.pendentes(SOFIA) if "aguarda ordens" in m.texto]
    assert len(avisos) == 1 and "Diego aguarda ordens há 4 h" in avisos[0] and "dispensar_persona" in avisos[0]
    assert ["Rafa" in m.texto for m in orq.mailbox.pendentes(DIEGO) if "aguarda ordens" in m.texto] == [True]


async def test_supervisor_e_revisor_nao_entram_na_contagem(cena: Cena) -> None:
    avisadas = cena.orq.ociosidade.verificar(INICIO + timedelta(days=2))
    cena.orq.ociosidade.verificar(INICIO + timedelta(days=4))
    assert SOFIA not in avisadas and OTTO not in avisadas
    assert cena.orq.ociosidade.aguardando_desde(SOFIA) is None


async def test_tarefa_atribuida_zera_a_contagem(cena: Cena) -> None:
    orq = cena.orq
    orq.ociosidade.verificar(INICIO)
    assert orq.ociosidade.aguardando_desde(DIEGO) == INICIO
    _tarefa_para(orq, "Diego")
    orq.ociosidade.verificar(INICIO + timedelta(hours=5))
    assert orq.ociosidade.aguardando_desde(DIEGO) is None
    assert not [m for m in orq.mailbox.pendentes(SOFIA) if "aguarda ordens" in m.texto]


async def test_limite_nulo_desliga_o_aviso(cena: Cena) -> None:
    orq = cena.orq
    orq.store.salvar_fabrica(replace(orq.store.carregar_fabrica(), ociosidade_max_h=None))
    orq.ociosidade.verificar(INICIO)
    assert orq.ociosidade.verificar(INICIO + timedelta(days=30)) == []


async def test_chefe_dispensa_quem_esta_sem_tarefa_e_a_memoria_fica(cena: Cena) -> None:
    orq = cena.orq
    orq.store.acrescentar_memoria(DIEGO, "lembrar disto")
    texto = await orq.ferramentas.dispensar_persona(_sofia(orq), "Diego", "sem demanda de dados")
    assert "dispensada" in texto
    diego = orq.store.obter_persona(DIEGO)
    assert not diego.ativo and "lembrar disto" in orq.store.ler_memoria(DIEGO)
    ultimo = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=orq.store.raiz, capture_output=True, text=True)
    assert ultimo.stdout.strip() == "Sofia: dispensa Diego (sem demanda de dados)"


async def test_dispensa_e_recusada_nos_casos_protegidos(cena: Cena) -> None:
    orq = cena.orq
    rafa = orq.store.obter_persona(RAFA)
    with pytest.raises(Recusa, match="não está abaixo"):
        await orq.ferramentas.dispensar_persona(rafa, "Diego", "x")
    with pytest.raises(Recusa, match="revisor de PR"):
        await orq.ferramentas.dispensar_persona(_sofia(orq), "Otto", "x")
    with pytest.raises(Recusa, match="motivo"):
        await orq.ferramentas.dispensar_persona(_sofia(orq), "Rafa", "  ")
    _tarefa_para(orq, "Diego")
    with pytest.raises(Recusa, match="tarefa aberta"):
        await orq.ferramentas.dispensar_persona(_sofia(orq), "Diego", "x")
    assert orq.store.obter_persona(DIEGO).ativo
