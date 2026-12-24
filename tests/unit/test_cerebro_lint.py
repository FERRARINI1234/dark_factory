"""Cérebro: o lint separa o que é erro (vocabulário, links quebrados) do que pede curadoria (lacunas)."""

from __future__ import annotations

from dark_factory.brain.grafo import Grafo
from dark_factory.brain.lint import verificar
from dark_factory.brain.nota import ler_nota


def _grafo(**notas: str) -> Grafo:
    return Grafo.montar(ler_nota(t, i.replace("__", "/")) for i, t in notas.items())


def test_cerebro_coerente_sai_limpo() -> None:
    r = verificar(
        _grafo(
            MAPA="---\ntipo: mapa\n---\n# Mapa\n\n[[negocio/pedido]]",
            negocio__pedido="---\ntipo: entidade\ndescricao: Uma venda.\n---\n# Pedido",
        )
    )
    assert r.limpo and r.lacunas == 0 and r.texto().startswith("Cérebro limpo")


def test_vocabulario_invalido_e_link_quebrado_sao_erros() -> None:
    r = verificar(
        _grafo(
            a=(
                "---\ntipo: receita\nconfianca: talvez\ndescricao: x\n---\n"
                "## Relações\n- parecido_com [[b]]\n- usa [[nada]]"
            ),
            b="---\ndescricao: y\n---\n# B",
        )
    )
    assert not r.limpo
    texto = "\n".join(r.erros)
    for esperado in ("tipo 'receita'", "confianca 'talvez'", "relação 'parecido_com'", "link quebrado usa [[nada]]"):
        assert esperado in texto


def test_lacunas_de_curadoria_nao_bloqueiam() -> None:
    r = verificar(
        _grafo(
            r1="---\ntipo: regra\ndescricao: a\nconfianca: a_confirmar\n---\n## Relações\n- contradiz [[r2]]",
            r2="---\ntipo: regra\ndescricao: b\n---\n# R2",
            solta="---\ntipo: padrao\n---\n# Solta",
        )
    )
    assert r.limpo
    assert r.contradicoes == ["`r1` contradiz `r2`"]
    assert r.a_confirmar == ["`r1` r1"]
    assert r.orfaos == ["`solta`"] and r.sem_descricao == ["`solta`"]


def test_regioes_externas_nao_entram_no_lint() -> None:
    g = Grafo.montar([ler_nota("[[quebrado]]", "kb:x/a", "kb:x")])
    assert verificar(g).limpo
