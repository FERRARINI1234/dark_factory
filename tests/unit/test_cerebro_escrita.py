"""Cérebro: registrar e atualizar notas, ligar nós, recusar o que foge do vocabulário e promover para uma KB."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.brain.escrita import EscritaInvalida, EscritorCerebro
from dark_factory.brain.grafo import Cerebro
from tests.support.cerebro import nota


@pytest.fixture
def fab(tmp_path: Path) -> Path:
    raiz = tmp_path / "fab"
    nota(raiz, "negocio/entidades/pedido", "# Pedido", tipo="entidade")
    nota(raiz, "codigo/vendas-preco", "# vendas/preco.py", tipo="modulo")
    return raiz


def test_registrar_cria_a_nota_no_lugar_da_taxonomia_com_relacoes_resolvidas(fab: Path) -> None:
    c = Cerebro(fab)
    id, criada = EscritorCerebro(fab).registrar(
        c.recarregar(),
        autor="Sofia",
        tipo="regra",
        titulo="Desconto progressivo",
        descricao="Acima de 100 unidades, 5%.",
        relacoes=[("aplica_se_a", "pedido"), ("implementada_em", "codigo/vendas-preco")],
        fontes=["repo:src/preco.py#L40"],
        confianca="inferida",
    )
    assert (id, criada) == ("negocio/regras/desconto-progressivo", True)
    g = c.recarregar()
    n = g.nos[id]
    assert (n.tipo, n.confianca, n.autor, n.fontes) == ("regra", "inferida", "Sofia", ("repo:src/preco.py#L40",))
    assert {(a.tipo, a.destino) for a in g.saida[id]} == {
        ("aplica_se_a", "negocio/entidades/pedido"),
        ("implementada_em", "codigo/vendas-preco"),
    }


def test_registrar_de_novo_atualiza_e_mantem_as_relacoes_antigas(fab: Path) -> None:
    c, e = Cerebro(fab), EscritorCerebro(fab)
    id, _ = e.registrar(
        c.recarregar(), autor="a", tipo="regra", titulo="R", descricao="v1", relacoes=[("aplica_se_a", "pedido")]
    )
    _, criada = e.registrar(
        c.recarregar(),
        autor="b",
        tipo="regra",
        titulo="R",
        descricao="v2",
        corpo="Texto novo.",
        relacoes=[("implementada_em", "codigo/vendas-preco")],
    )
    g = c.recarregar()
    assert not criada and g.nos[id].descricao == "v2" and "Texto novo." in g.nos[id].corpo
    assert len(g.saida[id]) == 2


@pytest.mark.parametrize(
    ("campo", "valor", "erro"),
    [
        ("tipo", "receita", "tipo 'receita'"),
        ("confianca", "talvez", "confianca"),
        ("relacoes", [("parecido_com", "pedido")], "relação 'parecido_com'"),
        ("relacoes", [("usa", "nao-existe")], "'nao-existe' não existe"),
    ],
)
def test_registrar_recusa_o_que_foge_do_vocabulario_ou_aponta_para_o_nada(
    fab: Path, campo: str, valor: object, erro: str
) -> None:
    args: dict[str, object] = {"tipo": "regra", "confianca": "verificada", "relacoes": []}
    args[campo] = valor
    with pytest.raises(EscritaInvalida, match=erro):
        EscritorCerebro(fab).registrar(Cerebro(fab).recarregar(), autor="a", titulo="X", descricao="d", **args)  # type: ignore[arg-type]


def test_ligar_acrescenta_a_relacao_uma_vez_so(fab: Path) -> None:
    c, e = Cerebro(fab), EscritorCerebro(fab)
    e.ligar(c.recarregar(), "codigo/vendas-preco", "usa", "pedido")
    e.ligar(c.recarregar(), "codigo/vendas-preco", "usa", "pedido")
    g = c.recarregar()
    assert [(a.tipo, a.destino) for a in g.saida["codigo/vendas-preco"]] == [("usa", "negocio/entidades/pedido")]


def test_regiao_externa_e_so_leitura(tmp_path: Path, fab: Path) -> None:
    kb = tmp_path / "comum"
    kb.mkdir()
    (kb / "padrao.md").write_text("# Padrão da empresa\n")
    c, e = Cerebro(fab, [str(kb)]), EscritorCerebro(fab)
    with pytest.raises(EscritaInvalida, match="só leitura"):
        e.ligar(c.recarregar(), "kb:comum/padrao", "usa", "pedido")
    e.ligar(c.recarregar(), "pedido", "exemplo_de", "kb:comum/padrao")  # ligar PARA a região externa pode


def test_promover_move_para_a_kb_e_reescreve_os_links(tmp_path: Path, fab: Path) -> None:
    kb = tmp_path / "Comum"
    nota(fab, "padroes/nomes", "# Nomes\n\nsnake_case.", tipo="padrao")
    nota(fab, "codigo/vendas-preco", "# preco\n\nSegue [[padroes/nomes]] e [[nomes]].", tipo="modulo")
    c, e = Cerebro(fab, [str(kb)]), EscritorCerebro(fab)

    novo = e.promover(c.recarregar(), "padroes/nomes", kb)

    assert novo == "kb:comum/nomes"
    assert (kb / "nomes.md").exists() and not (fab / "cerebro" / "padroes" / "nomes.md").exists()
    g = c.recarregar()
    assert not g.quebrados
    assert {a.destino for a in g.saida["codigo/vendas-preco"]} == {"kb:comum/nomes"}
