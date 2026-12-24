"""Catálogo de agentes base (arquivos .md com frontmatter) e o contexto composto de cada sessão."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dark_factory.catalog.agents import AgenteNaoEncontrado, Catalogo
from dark_factory.domain.models import CatalogoAgentes, Fabrica, Persona, Provedor
from dark_factory.prompting.compose import ContextoSessao, compor_contexto

AGENTE = "---\nname: python-developer\ndescription: Python dev\n---\n# Python Developer\nEscreva testes.\n"


@pytest.fixture
def catalogo(tmp_path: Path) -> Catalogo:
    """Catálogo externo com um agente válido e um arquivo sem frontmatter, mais a pasta da fábrica vazia."""
    externo = tmp_path / "agents" / "code"
    externo.mkdir(parents=True)
    (externo / "python-developer.md").write_text(AGENTE)
    (externo / "sem-frontmatter.md").write_text("# nada\n")
    (tmp_path / "fab" / "agentes").mkdir(parents=True)
    fab = Fabrica(
        raiz=tmp_path / "fab",
        nome="t",
        repo_alvo="x",
        catalogos_agentes=(CatalogoAgentes(Provedor.CLAUDE, str(tmp_path / "agents")),),
    )
    return Catalogo(fab)


def _persona(nome: str, agente: str = "python-developer", **kw: Any) -> Persona:
    return Persona(
        uuid=f"u-{nome}", nome=nome, funcao="Dev", provedor=Provedor.CLAUDE, modelo="m", agente_base=agente, **kw
    )


def test_lista_so_arquivos_com_frontmatter_name_mais_os_embutidos(catalogo: Catalogo) -> None:
    agentes = {a.nome: a.origem for a in catalogo.listar()}
    assert agentes == {"python-developer": agentes["python-developer"], "bibliotecaria": "embutido (dark_factory)"}


def test_resolve_agente_do_catalogo_pelo_nome(catalogo: Catalogo) -> None:
    assert catalogo.resolver("python-developer").descricao == "Python dev"


def test_resolve_agente_avulso_pelo_caminho_do_arquivo(catalogo: Catalogo, tmp_path: Path) -> None:
    avulso = tmp_path / "avulso.md"
    avulso.write_text("---\nname: avulso\n---\ncorpo\n")
    assert catalogo.resolver(str(avulso)).nome == "avulso"


def test_resolver_agente_inexistente_e_erro(catalogo: Catalogo) -> None:
    with pytest.raises(AgenteNaoEncontrado):
        catalogo.resolver("inexistente")


def test_usado_por_lista_as_personas_com_aquele_agente_base(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("python-developer")
    personas = [_persona("Diego"), _persona("Rafa"), _persona("Lia", "tdd")]
    assert [p.nome for p in Catalogo.usado_por(agente, personas)] == ["Diego", "Rafa"]


def test_duplicar_cria_copia_na_pasta_da_fabrica_sem_tocar_o_original(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("python-developer")
    copia = catalogo.duplicar(agente, "Diego")
    assert copia.nome == "python-developer-diego"
    assert copia.caminho.parent == catalogo.pasta_fabrica
    assert "Escreva testes." in copia.corpo
    assert catalogo.resolver("python-developer").caminho != copia.caminho


def test_salvar_texto_edita_o_arquivo_original(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("python-developer")
    catalogo.salvar_texto(agente, AGENTE.replace("Escreva testes.", "Use dataclass frozen."))
    assert "dataclass frozen" in catalogo.resolver("python-developer").corpo


def test_contexto_da_sessao_reune_persona_chefe_agente_memoria_e_handoff(catalogo: Catalogo) -> None:
    diego = _persona("Diego", quem_sou="Direto.", skills=("python",))
    sofia = _persona("Sofia")
    texto = compor_contexto(
        ContextoSessao(
            persona=diego,
            agente=catalogo.resolver("python-developer"),
            memoria="## Aprendizados\n- O repo usa uv.",
            chefe=sofia,
            subordinados=(),
            handoff="Fiz o parser; faltam testes.",
        )
    )
    for trecho in (
        "dark_factory",
        "Você é **Diego**",
        "Chefe: Sofia",
        "Escreva testes.",
        "O repo usa uv.",
        "faltam testes",
    ):
        assert trecho in texto


def _contexto(catalogo: Catalogo, persona: Persona, mapa: str = "") -> str:
    return compor_contexto(
        ContextoSessao(
            persona=persona,
            agente=catalogo.resolver("python-developer"),
            memoria="",
            chefe=None,
            subordinados=(),
            mapa=mapa,
        )
    )


def test_contexto_leva_o_mapa_do_cerebro_e_a_regra_de_consulta(catalogo: Catalogo) -> None:
    texto = _contexto(catalogo, _persona("Diego"), "# Mapa\n\n- [[negocio/MAPA]] vendas e frete")
    assert "# Mapa do cérebro" in texto and "vendas e frete" in texto
    assert "cerebro_contexto" in texto
    assert "(ainda vazio" in _contexto(catalogo, _persona("Diego"))


def test_mapa_grande_demais_e_cortado_com_aviso(catalogo: Catalogo) -> None:
    linhas = "\n".join(f"- [[nota-{i}]] linha do mapa" for i in range(1000))
    texto = _contexto(catalogo, _persona("Diego"), linhas)
    assert "mapa cortado" in texto and "nota-999" not in texto


def test_habilidade_embutida_entra_inteira_so_para_quem_a_tem(catalogo: Catalogo) -> None:
    curadora = _contexto(catalogo, _persona("Bia", skills=("cerebro-curar", "python")))
    assert "## Habilidade: cerebro-curar" in curadora
    assert "## Habilidade: cerebro-curar" not in _contexto(catalogo, _persona("Diego"))


def test_bibliotecaria_vem_embutida_e_cita_as_habilidades(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("bibliotecaria")
    assert "cerebro-mapear-codigo" in agente.corpo and "cerebro-curar" in agente.corpo
