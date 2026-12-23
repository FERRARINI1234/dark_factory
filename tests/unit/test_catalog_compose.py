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


def test_lista_so_agentes_com_nome(catalogo: Catalogo) -> None:
    assert [a.nome for a in catalogo.listar()] == ["python-developer"]


def test_resolve_por_nome_e_por_caminho(catalogo: Catalogo, tmp_path: Path) -> None:
    assert catalogo.resolver("python-developer").descricao == "Python dev"
    avulso = tmp_path / "avulso.md"
    avulso.write_text("---\nname: avulso\n---\ncorpo\n")
    assert catalogo.resolver(str(avulso)).nome == "avulso"
    with pytest.raises(AgenteNaoEncontrado):
        catalogo.resolver("inexistente")


def test_usado_por_e_duplicar(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("python-developer")
    personas = [_persona("Diego"), _persona("Rafa"), _persona("Lia", "tdd")]
    assert [p.nome for p in Catalogo.usado_por(agente, personas)] == ["Diego", "Rafa"]
    copia = catalogo.duplicar(agente, "Diego")
    assert copia.nome == "python-developer-diego"
    assert copia.caminho.parent == catalogo.pasta_fabrica
    assert "Escreva testes." in copia.corpo
    assert catalogo.resolver("python-developer").caminho != copia.caminho


def test_salvar_texto_edita_o_original(catalogo: Catalogo) -> None:
    agente = catalogo.resolver("python-developer")
    catalogo.salvar_texto(agente, AGENTE.replace("Escreva testes.", "Use dataclass frozen."))
    assert "dataclass frozen" in catalogo.resolver("python-developer").corpo


def test_contexto_composto(catalogo: Catalogo) -> None:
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
