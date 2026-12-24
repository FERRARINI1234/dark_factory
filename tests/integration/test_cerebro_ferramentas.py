"""Cérebro pelo MCP da fábrica: uma persona registra, liga e consulta; fábricas antigas migram sozinhas."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace

import pytest

from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens, app_mcp, criar_servidor_mcp
from dark_factory.mcp_server.tools import FerramentasFabrica, Recusa
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore
from dark_factory.store.frontmatter_io import ler_md
from tests.support.cerebro import nota
from tests.support.dubles import CorreioMemoria, FluxoNulo
from tests.support.equipe import DIEGO, SOFIA
from tests.support.git import git
from tests.support.orquestracao import MontarCena, demanda, eco
from tests.support.servidor import chamar_ferramenta, servidor_no_ar


@pytest.fixture
async def url_diego(fabrica: FactoryStore) -> AsyncIterator[str]:
    wt = Worktrees(fabrica.raiz)
    ferramentas = FerramentasFabrica(fabrica, wt, Integracao(wt), CorreioMemoria(), FluxoNulo(), EventBus())
    tokens = Tokens()
    _, app = app_mcp(criar_servidor_mcp(ferramentas, tokens))
    async with servidor_no_ar(app) as base:
        yield f"{base}/mcp/{tokens.emitir(DIEGO)}"


async def test_persona_registra_liga_e_acha_pelo_contexto(url_diego: str, fabrica: FactoryStore) -> None:
    erro, texto = await chamar_ferramenta(
        url_diego, "cerebro_registrar", tipo="entidade", titulo="Pedido", descricao="Uma venda com itens."
    )
    assert not erro and "negocio/entidades/pedido" in texto
    erro, texto = await chamar_ferramenta(
        url_diego,
        "cerebro_registrar",
        tipo="regra",
        titulo="Frete grátis",
        descricao="Pedidos acima de R$ 300 não pagam frete.",
        relacoes=["aplica_se_a [[pedido]]"],
        fontes=["spec:SPEC-001"],
    )
    assert not erro, texto
    assert "cerebro: cria negocio/regras/frete-gratis (Diego)" in git(fabrica.raiz, "log", "--format=%s", "-1")

    erro, texto = await chamar_ferramenta(url_diego, "cerebro_contexto", tema="frete do pedido")
    assert not erro and "Frete grátis" in texto and "aplica_se_a → `negocio/entidades/pedido`" in texto

    erro, texto = await chamar_ferramenta(url_diego, "cerebro_caminho", de="frete-gratis", ate="pedido")
    assert not erro and "aplica_se_a" in texto


async def test_registro_invalido_volta_como_erro_com_o_motivo(url_diego: str) -> None:
    erro, texto = await chamar_ferramenta(
        url_diego, "cerebro_registrar", tipo="regra", titulo="X", descricao="d", relacoes=["usa fantasma"]
    )
    assert erro and "'fantasma' não existe" in texto


async def test_no_inexistente_sugere_parecidos(url_diego: str) -> None:
    await chamar_ferramenta(url_diego, "cerebro_registrar", tipo="entidade", titulo="Cliente", descricao="Quem compra.")
    erro, texto = await chamar_ferramenta(url_diego, "cerebro_ler", no="clientes cadastro")
    assert erro and "Talvez: negocio/entidades/cliente" in texto


async def test_fabrica_antiga_migra_adr_notes_e_knowledgebase_ao_subir(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    raiz = fabrica.raiz
    (raiz / "cerebro" / "MAPA.md").unlink()
    for pasta, arquivo, texto in [
        ("adr", "ADR-0001-uv.md", "---\nnumero: 1\n---\n# Usar uv\n"),
        ("notes", "2026-01-01-nota.md", "# Nota\n"),
        ("knowledgebase", "testes.md", "# Testes\n"),
    ]:
        (raiz / pasta).mkdir()
        (raiz / pasta / arquivo).write_text(texto)
    fabrica.commit("layout antigo")

    montar_cena(fabrica, padrao=eco)

    assert not (raiz / "adr").exists() and not (raiz / "notes").exists() and not (raiz / "knowledgebase").exists()
    meta, _ = ler_md(raiz / "cerebro" / "arquitetura" / "decisoes" / "ADR-0001-uv.md")
    assert meta["tipo"] == "decisao" and meta["numero"] == 1
    assert (raiz / "cerebro" / "notas" / "testes.md").exists() and (raiz / "cerebro" / "MAPA.md").exists()
    assert "cerebro: migra" in git(raiz, "log", "--format=%s", "-1")


async def test_chefe_designa_habilidade_embutida_mesmo_com_catalogo_de_skills_fechado(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), skills_disponiveis=("python",)))
    fabrica.commit("catálogo de skills fechado")
    orq = montar_cena(fabrica, padrao=eco).orq
    sofia = fabrica.obter_persona(SOFIA)
    orq.ferramentas.designar_habilidades(sofia, "Diego", skills=["cerebro-curar"])
    assert fabrica.obter_persona(DIEGO).skills == ("cerebro-curar",)
    with pytest.raises(Recusa, match="jardinagem"):
        orq.ferramentas.designar_habilidades(sofia, "Diego", skills=["jardinagem"])


async def test_sessao_da_persona_leva_o_mapa_do_cerebro(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    nota(fabrica.raiz, "MAPA", "# Mapa\n\nVendas com frete grátis acima de 300.", tipo="mapa")
    fabrica.commit("mapa")
    cena = montar_cena(fabrica, padrao=eco)
    demanda(cena.orq, "Demanda: x")
    await cena.esperar_quieto()
    contexto = cena.especificacao("Sofia").contexto_md.read_text()
    assert "# Mapa do cérebro" in contexto and "frete grátis acima de 300" in contexto
