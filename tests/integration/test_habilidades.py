from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import FactoryStore
from tests.fakes import DIEGO, OTTO, SOFIA, fabrica_com_equipe, persona
from tests.integration.test_api import _orq
from tests.integration.test_orquestrador import demanda, esperar_quieto

CATALOGO = {
    "context7": {"type": "http", "url": "https://mcp.context7.com/mcp"},
    "exa": {"type": "http", "url": "https://mcp.exa.ai/mcp"},
}


@pytest.fixture
def orq(store_api: FactoryStore) -> Orquestrador:
    f = store_api.carregar_fabrica()
    store_api.salvar_fabrica(replace(f, mcps_disponiveis=CATALOGO, skills_disponiveis=("python", "tdd", "sql")))
    return _orq(store_api)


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


async def test_chefe_intermediario_alcanca_sub_arvore(tmp_path: Path, repo_remoto: Path) -> None:
    store = fabrica_com_equipe(tmp_path / "fab2", repo_remoto)
    store.salvar_persona(persona("Bruno", "dddddddd-0000-0000-0000-000000000004", DIEGO))
    o = _orq(store)
    o.ferramentas.designar_habilidades(store.obter_persona(SOFIA), "Bruno", skills=["sql"])
    assert store.obter_persona("dddddddd-0000-0000-0000-000000000004").skills == ("sql",)
    with pytest.raises(Recusa):
        o.ferramentas.designar_habilidades(store.obter_persona(OTTO), "Bruno", skills=["sql"])


async def test_mcps_designados_entram_na_sessao(orq: Orquestrador) -> None:
    orq.ferramentas.designar_habilidades(orq.store.obter_persona(SOFIA), "Diego", mcps=["context7"])
    orq.store.salvar_persona(replace(orq.store.obter_persona(SOFIA), mcps=("exa", "inexistente")))
    demanda(orq, "Demanda: x")
    await esperar_quieto(orq)
    spec = orq.supervisor._especificacao(orq.store.obter_persona(SOFIA), None, None)
    assert set(spec.mcp_servers) == {"exa", "dark-factory"}
    spec_diego = orq.supervisor._especificacao(orq.store.obter_persona(DIEGO), None, None)
    assert spec_diego.mcp_servers["context7"] == CATALOGO["context7"]
    await orq.parar()
