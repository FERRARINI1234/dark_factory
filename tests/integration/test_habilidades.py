"""Skills e MCPs que um chefe designa para a sua equipe, e como chegam à sessão de cada persona."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, OTTO, RAFA, SOFIA, persona
from tests.support.orquestracao import Cena, MontarCena, demanda, eco, mensagem_para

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


async def test_chefe_adiciona_skills_e_mcps_e_a_persona_e_avisada(orq: Orquestrador) -> None:
    texto = orq.ferramentas.designar_habilidades(
        orq.store.obter_persona(SOFIA), "Diego", skills=["python", "tdd"], mcps=["context7"]
    )
    assert "context7" in texto
    diego = orq.store.obter_persona(DIEGO)
    assert diego.skills == ("python", "tdd") and diego.mcps == ("context7",)
    assert "context7" in orq.mailbox.pendentes(DIEGO)[-1].texto


async def test_modo_remover_tira_so_o_que_foi_pedido(orq: Orquestrador) -> None:
    f, sofia = orq.ferramentas, orq.store.obter_persona(SOFIA)
    f.designar_habilidades(sofia, "Diego", skills=["python", "tdd"])
    f.designar_habilidades(sofia, "Diego", skills=["tdd"], modo="remover")
    assert orq.store.obter_persona(DIEGO).skills == ("python",)


async def test_modo_substituir_troca_a_lista_inteira(orq: Orquestrador) -> None:
    f, sofia = orq.ferramentas, orq.store.obter_persona(SOFIA)
    f.designar_habilidades(sofia, "Diego", mcps=["context7"])
    f.designar_habilidades(sofia, "Diego", mcps=["exa"], modo="substituir")
    assert orq.store.obter_persona(DIEGO).mcps == ("exa",)


async def test_ver_minha_equipe_mostra_as_skills_e_o_catalogo(orq: Orquestrador) -> None:
    f, sofia = orq.ferramentas, orq.store.obter_persona(SOFIA)
    f.designar_habilidades(sofia, "Diego", skills=["python"])
    equipe = f.ver_minha_equipe(sofia)
    assert "skills: python" in equipe and "Catálogo da fábrica" in equipe


@pytest.mark.parametrize(
    ("chefe", "alvo", "skills", "mcps", "motivo"),
    [
        (DIEGO, "Otto", ["python"], None, "não está abaixo"),
        (SOFIA, "Diego", None, ["github"], "fora do catálogo"),
        (SOFIA, "Diego", ["cobol"], None, "Skills fora"),
    ],
    ids=["fora-da-propria-equipe", "mcp-fora-do-catalogo", "skill-fora-do-catalogo"],
)
async def test_designacao_recusada(
    orq: Orquestrador, chefe: str, alvo: str, skills: list[str] | None, mcps: list[str] | None, motivo: str
) -> None:
    with pytest.raises(Recusa, match=motivo):
        orq.ferramentas.designar_habilidades(orq.store.obter_persona(chefe), alvo, skills=skills, mcps=mcps)


async def test_chefe_alcanca_toda_a_sub_arvore_e_um_par_nao(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    """Rafa responde ao Diego, que responde à Sofia: Sofia designa para Rafa; Otto, par do Diego, não."""
    store = fabrica
    store.salvar_persona(persona("Rafa", RAFA, DIEGO))
    o = montar_cena(store, padrao=eco).orq
    o.ferramentas.designar_habilidades(store.obter_persona(SOFIA), "Rafa", skills=["sql"])
    assert store.obter_persona(RAFA).skills == ("sql",)
    with pytest.raises(Recusa):
        o.ferramentas.designar_habilidades(store.obter_persona(OTTO), "Rafa", skills=["sql"])


async def test_mcps_designados_e_do_catalogo_entram_na_sessao_e_os_desconhecidos_nao(cena: Cena) -> None:
    orq = cena.orq
    orq.ferramentas.designar_habilidades(orq.store.obter_persona(SOFIA), "Diego", mcps=["context7"])
    orq.store.salvar_persona(replace(orq.store.obter_persona(SOFIA), mcps=("exa", "inexistente")))
    demanda(orq, "Demanda: x")
    await cena.esperar_quieto()
    assert set(cena.especificacao("Sofia").mcp_servers) == {"exa", "dark-factory"}
    assert cena.especificacao("Diego").mcp_servers["context7"] == CATALOGO["context7"]


async def test_chefe_ajusta_a_personalidade_de_quem_esta_abaixo_e_ela_entra_no_prompt(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    cena = montar_cena(fabrica, padrao=eco)
    f = cena.orq.ferramentas
    f.ajustar_personalidade(fabrica.obter_persona(SOFIA), "Diego", "Tom: didático. Colaboração: pergunta cedo.")
    assert fabrica.obter_persona(DIEGO).personalidade == "Tom: didático. Colaboração: pergunta cedo."
    with pytest.raises(Recusa, match="não está abaixo"):
        f.ajustar_personalidade(fabrica.obter_persona(OTTO), "Diego", "Tom: seco.")
    mensagem_para(cena.orq, DIEGO, "oi")
    await cena.esperar_quieto()
    contexto = cena.especificacao("Diego").contexto_md.read_text()
    assert "## Sua personalidade\nTom: didático." in contexto


async def test_aprendizado_vai_para_a_secao_pedida(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    f = montar_cena(fabrica, padrao=eco).orq.ferramentas
    diego = fabrica.obter_persona(DIEGO)
    f.registrar_aprendizado(diego, "O dono quer commits pequenos.", secao="preferencias")
    assert "O dono quer commits pequenos." in fabrica.ler_memoria(DIEGO).split("## Preferências do dono")[1]
    with pytest.raises(Recusa, match="secao deve ser"):
        f.registrar_aprendizado(diego, "x", secao="diario")
    with pytest.raises(Recusa, match="veio vazia"):
        f.reescrever_memoria(diego, "  ")
