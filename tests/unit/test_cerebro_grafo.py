"""Cérebro: o formato da nota (frontmatter + relações tipadas) e o grafo montado a partir das notas."""

from __future__ import annotations

import os
import time
from pathlib import Path

from dark_factory.brain.grafo import Cerebro, Grafo
from dark_factory.brain.nota import Relacao, ler_nota
from tests.support.cerebro import nota

REGRA = """---
tipo: regra
titulo: Desconto progressivo
descricao: Pedidos acima de 100 unidades ganham 5%.
tags: [vendas, preco]
fontes: [repo:src/preco.py#L40]
confianca: inferida
---
Vale para o atacado. Ver também [[glossario]].

## Relações
- aplica_se_a [[negocio/entidades/pedido]]
- decidida_em [[ADR-0004-precos|a ADR de preços]]
- contradiz [[RN-0002]]

## Exemplos
Compra de 150 unidades: [[negocio/indicadores/ticket-medio]].
"""


def test_nota_le_frontmatter_e_separa_relacoes_tipadas_dos_links_soltos() -> None:
    n = ler_nota(REGRA, "negocio/regras/RN-0001")
    assert (n.tipo, n.titulo, n.confianca) == ("regra", "Desconto progressivo", "inferida")
    assert n.tags == ("vendas", "preco") and n.fontes == ("repo:src/preco.py#L40",)
    assert n.relacoes == (
        Relacao("aplica_se_a", "negocio/entidades/pedido"),
        Relacao("decidida_em", "ADR-0004-precos"),
        Relacao("contradiz", "RN-0002"),
        Relacao("menciona", "glossario"),
        Relacao("menciona", "negocio/indicadores/ticket-medio"),
    )


def test_nota_sem_frontmatter_tira_titulo_e_descricao_do_corpo() -> None:
    n = ler_nota("# Deploy da API\n\nSobe com `make deploy`.\n\n- passo 1\n", "operacao/deploy")
    assert (n.tipo, n.titulo, n.descricao) == ("nota", "Deploy da API", "Sobe com `make deploy`.")
    assert not n.somente_leitura


def _grafo(*notas: tuple[str, str]) -> Grafo:
    return Grafo.montar(ler_nota(texto, id) for id, texto in notas)


def test_grafo_resolve_caminho_nome_unico_e_maiusculas_e_registra_backlinks() -> None:
    g = _grafo(
        ("negocio/regras/RN-0001", REGRA),
        ("negocio/entidades/pedido", "# Pedido"),
        ("arquitetura/decisoes/ADR-0004-precos", "# Preços"),
        ("negocio/regras/RN-0002", "# Preço fixo"),
        ("negocio/glossario", "# Glossário"),
        ("negocio/indicadores/ticket-medio", "# Ticket"),
    )
    assert not g.quebrados
    destinos = {(a.tipo, a.destino) for a in g.saida["negocio/regras/RN-0001"]}
    assert ("decidida_em", "arquitetura/decisoes/ADR-0004-precos") in destinos
    assert ("contradiz", "negocio/regras/RN-0002") in destinos
    assert [a.origem for a in g.entrada["negocio/entidades/pedido"]] == ["negocio/regras/RN-0001"]


def test_grafo_aponta_links_quebrados_e_nome_ambiguo() -> None:
    g = _grafo(
        ("a/x", "Ver [[inexistente]] e [[dup]]."),
        ("b/dup", "# 1"),
        ("c/dup", "# 2"),
    )
    assert {q.alvo for q in g.quebrados} == {"inexistente", "dup"}


def test_orfaos_sao_notas_do_cerebro_sem_ligacao_exceto_mapas() -> None:
    g = _grafo(("MAPA", "---\ntipo: mapa\n---\n# Mapa"), ("solta", "# Solta"), ("a", "[[b]]"), ("b", "# B"))
    assert g.orfaos() == ["solta"]


def test_cerebro_le_notas_personas_e_kb_externa_no_formato_de_dominio(tmp_path: Path) -> None:
    fab = tmp_path / "fab"
    nota(fab, "MAPA", "# Projeto\n\n- [[negocio/regras/RN-0001]]\n", tipo="mapa")
    nota(fab, "negocio/regras/RN-0001", "Usa [[kb:dax/concepts/calculate]].", tipo="regra", titulo="Regra 1")
    (fab / "personas" / "sofia").mkdir(parents=True)
    (fab / "personas" / "sofia" / "PERSONA.md").write_text("---\nnome: Sofia\nfuncao: Supervisora\n---\nCoordena.\n")
    kb = tmp_path / "DAX"
    (kb / "concepts").mkdir(parents=True)
    (kb / "_domain.yaml").write_text("description: Linguagem DAX do Power BI\n")
    (kb / "index.md").write_text("# DAX\n\nVeja [[concepts/calculate]].\n")
    (kb / "concepts" / "calculate.md").write_text("# CALCULATE\n\nMuda o contexto de filtro.\n")

    g = Cerebro(fab, [str(kb)]).recarregar()

    assert set(g.nos) == {
        "MAPA",
        "negocio/regras/RN-0001",
        "personas/sofia",
        "kb:dax/index",
        "kb:dax/concepts/calculate",
    }
    assert g.nos["personas/sofia"].tipo == "persona" and g.nos["personas/sofia"].titulo == "Sofia (Supervisora)"
    assert g.nos["kb:dax/index"].descricao == "Linguagem DAX do Power BI"
    assert g.nos["kb:dax/index"].somente_leitura
    assert not g.quebrados  # o link relativo dentro da KB resolve para kb:dax/concepts/calculate
    assert [a.destino for a in g.saida["kb:dax/index"]] == ["kb:dax/concepts/calculate"]


def test_recarregar_rele_so_o_arquivo_que_mudou(tmp_path: Path) -> None:
    fab = tmp_path / "fab"
    a = nota(fab, "a", "# A antiga")
    nota(fab, "b", "# B")
    c = Cerebro(fab)
    antes = c.recarregar()
    b_antes = antes.nos["b"]

    a.write_text("# A nova\n\n[[b]]")
    os.utime(a, (time.time() + 5, time.time() + 5))
    depois = c.recarregar()

    assert depois.nos["a"].titulo == "A nova"
    assert depois.nos["b"] is b_antes  # não foi relido
    assert [x.origem for x in depois.entrada["b"]] == ["a"]


def test_cerebro_com_mil_notas_monta_em_menos_de_um_segundo(tmp_path: Path) -> None:
    fab = tmp_path / "fab"
    for i in range(1000):
        nota(fab, f"notas/n{i}", f"# Nota {i}\n\n[[notas/n{(i + 1) % 1000}]] e [[notas/n{(i * 7) % 1000}]]")
    inicio = time.perf_counter()
    g = Cerebro(fab).recarregar()
    assert len(g.nos) == 1000 and not g.quebrados
    assert time.perf_counter() - inicio < 1.0
