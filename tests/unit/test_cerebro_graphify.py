"""Graphify opcional: o grafo de funções e classes dele vira uma nota por módulo, com depende_de entre módulos.
O graph.json aqui tem a forma do que o `graphify extract --code-only` grava (nodes/links)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dark_factory.brain.grafo import Cerebro
from dark_factory.brain.graphify import gravar, modulos_do_grafo
from tests.support.cerebro import nota


def _no(id: str, label: str, arquivo: str, tipo: str = "code", linha: int = 1) -> dict[str, Any]:
    return {"id": id, "label": label, "file_type": tipo, "source_file": arquivo, "source_location": f"L{linha}"}


GRAFO: dict[str, Any] = {
    "nodes": [
        _no("loja_frete", "frete.py", "loja/frete.py"),
        _no("loja_frete_calcular", "calcular()", "loja/frete.py", linha=5),
        _no("r1", "Cálculo de frete da loja.", "loja/frete.py", "rationale", 1),
        _no("r2", "Detalhe interno.", "loja/frete.py", "rationale", 9),
        _no("loja_pedido", "pedido.py", "loja/pedido.py"),
        _no("loja_pedido_pedido", "Pedido", "loja/pedido.py", linha=3),
        _no("conceito", "frete", ""),
    ],
    "links": [
        {"source": "loja_frete_calcular", "target": "loja_pedido_pedido", "relation": "uses"},
        {"source": "loja_frete", "target": "loja_frete_calcular", "relation": "contains"},
        {"source": "loja_pedido_pedido", "target": "conceito", "relation": "references"},
    ],
}


def test_agrega_funcoes_e_classes_em_modulos_com_dependencias() -> None:
    frete, pedido = modulos_do_grafo(GRAFO)
    assert (frete.caminho, frete.docstring, frete.define) == (
        "loja/frete.py",
        "Cálculo de frete da loja.",
        ["calcular()"],
    )
    assert frete.depende == {"loja/pedido.py"} and pedido.depende == set()
    assert frete.id == "codigo/loja-frete" and pedido.descricao == "Define Pedido"


def test_grava_as_notas_ligadas_e_preserva_as_escritas_a_mao(tmp_path: Path) -> None:
    raiz = tmp_path / "fab"
    nota(raiz, "codigo/loja-pedido", "# pedido\n\nEscrita pela Bibliotecária.", tipo="modulo", descricao="À mão.")

    r = gravar(raiz, modulos_do_grafo(GRAFO))

    assert (r.criadas, r.atualizadas, r.preservadas) == (1, 0, 1)
    g = Cerebro(raiz).recarregar()
    assert [(a.tipo, a.destino) for a in g.saida["codigo/loja-frete"]] == [("depende_de", "codigo/loja-pedido")]
    assert g.nos["codigo/loja-frete"].fontes == ("repo:loja/frete.py",)
    assert "Escrita pela Bibliotecária" in g.nos["codigo/loja-pedido"].corpo

    assert gravar(raiz, modulos_do_grafo(GRAFO)).atualizadas == 1
