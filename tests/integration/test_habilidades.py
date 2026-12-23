from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, OTTO, RAFA, SOFIA, persona
from tests.support.orquestracao import Cena, MontarCena, demanda, eco

CATALOGO = {
    "context7": {"type": "http", "url": "https://mcp.context7.com/mcp"},
    "exa": {"type": "http", "url": "https://mcp.exa.ai/mcp"},
}


@pytest.fixture
def cena(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> Cena:
    f = fabrica_clonada.carregar_fabrica()
    fabrica_clonada.salvar_fabrica(replace(f, mcps_disponiveis=CATALOGO, skills_disponiveis=("python", "tdd", "sql")))
    return montar_cena(fabrica_clonada, padrao=eco)


@pytest.fixture
def orq(cena: Cena) -> Orquestrador:
    return cena.orq


async def test_chefe_designa_e_remove(orq: Orquestrador) -> None:
    f, sofia = orq.ferramentas, orq.store.obter_persona(SOFIA)
    texto = f.designar_habilidades(sofia, "Diego", skills=["python", "tdd"], mcps=["context7"])
    assert "context7" in texto
    diego = orq.store.obter_persona(DIEGO)
    assert diego.skills == ("python", "tdd") and diego.mcps == ("context7",)
    assert "context7" in orq.mailbox.pendentes(DIEGO)[-1].texto
    f.designar_habilidades(sofia, "Diego", skills=["tdd"], modo="remover")
    assert orq.store.obter_persona(DIEGO).skills == ("python",)
    f.designar_habilidades(sofia, "Diego", mcps=["exa"], modo="substituir")
    assert orq.store.obter_persona(DIEGO).mcps == ("exa",)
    assert "skills: python" in f.ver_minha_equipe(sofia) and "Catálogo da fábrica" in f.ver_minha_equipe(sofia)


async def test_recusas(orq: Orquestrador) -> None:
    f = orq.ferramentas
    with pytest.raises(Recusa, match="não está abaixo"):
        f.designar_habilidades(orq.store.obter_persona(DIEGO), "Otto", skills=["python"])
    with pytest.raises(Recusa, match="fora do catálogo"):
        f.designar_habilidades(orq.store.obter_persona(SOFIA), "Diego", mcps=["github"])
    with pytest.raises(Recusa, match="Skills fora"):
        f.designar_habilidades(orq.store.obter_persona(SOFIA), "Diego", skills=["cobol"])


async def test_chefe_intermediario_alcanca_sub_arvore(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    store = fabrica
    store.salvar_persona(persona("Rafa", RAFA, DIEGO))
    o = montar_cena(store, padrao=eco).orq
    o.ferramentas.designar_habilidades(store.obter_persona(SOFIA), "Rafa", skills=["sql"])
    assert store.obter_persona(RAFA).skills == ("sql",)
    with pytest.raises(Recusa):
        o.ferramentas.designar_habilidades(store.obter_persona(OTTO), "Rafa", skills=["sql"])


async def test_mcps_designados_entram_na_sessao(cena: Cena) -> None:
    orq = cena.orq
    orq.ferramentas.designar_habilidades(orq.store.obter_persona(SOFIA), "Diego", mcps=["context7"])
    orq.store.salvar_persona(replace(orq.store.obter_persona(SOFIA), mcps=("exa", "inexistente")))
    demanda(orq, "Demanda: x")
    await cena.esperar_quieto()
    spec = orq.supervisor._especificacao(orq.store.obter_persona(SOFIA), None, None)
    assert set(spec.mcp_servers) == {"exa", "dark-factory"}
    spec_diego = orq.supervisor._especificacao(orq.store.obter_persona(DIEGO), None, None)
    assert spec_diego.mcp_servers["context7"] == CATALOGO["context7"]
