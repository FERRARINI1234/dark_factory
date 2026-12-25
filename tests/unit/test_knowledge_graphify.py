"""Optional Graphify: its graph of functions and classes becomes one note per module, with depends_on between
modules. The graph.json here has the shape of what `graphify extract --code-only` writes (nodes/links)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dark_factory.knowledge.graph import Knowledge
from dark_factory.knowledge.graphify import graph_modules, write
from tests.support.knowledge import note


def _node(id: str, label: str, file: str, kind: str = "code", line: int = 1) -> dict[str, Any]:
    return {"id": id, "label": label, "file_type": kind, "source_file": file, "source_location": f"L{line}"}


GRAPH: dict[str, Any] = {
    "nodes": [
        _node("shop_shipping", "shipping.py", "shop/shipping.py"),
        _node("shop_shipping_compute", "compute()", "shop/shipping.py", line=5),
        _node("r1", "Shop shipping cost.", "shop/shipping.py", "rationale", 1),
        _node("r2", "Internal detail.", "shop/shipping.py", "rationale", 9),
        _node("shop_order", "order.py", "shop/order.py"),
        _node("shop_order_order", "Order", "shop/order.py", line=3),
        _node("concept", "shipping", ""),
    ],
    "links": [
        {"source": "shop_shipping_compute", "target": "shop_order_order", "relation": "uses"},
        {"source": "shop_shipping", "target": "shop_shipping_compute", "relation": "contains"},
        {"source": "shop_order_order", "target": "concept", "relation": "references"},
    ],
}


def test_groups_functions_and_classes_into_modules_with_dependencies() -> None:
    order, shipping = graph_modules(GRAPH)
    assert (shipping.path, shipping.docstring, shipping.define) == (
        "shop/shipping.py",
        "Shop shipping cost.",
        ["compute()"],
    )
    assert shipping.depends == {"shop/order.py"} and order.depends == set()
    assert shipping.id == "code/shop-shipping" and order.description == "Defines Order"


def test_writes_linked_notes_and_keeps_hand_written_ones(tmp_path: Path) -> None:
    root = tmp_path / "fac"
    note(root, "code/shop-order", "# order\n\nWritten by the Librarian.", kind="module", description="By hand.")

    r = write(root, graph_modules(GRAPH))

    assert (r.created_items, r.updated_items, r.preserved) == (1, 0, 1)
    g = Knowledge(root).reload()
    assert [(a.kind, a.destination) for a in g.outgoing["code/shop-shipping"]] == [("depends_on", "code/shop-order")]
    assert g.nodes["code/shop-shipping"].sources == ("repo:shop/shipping.py",)
    assert "Written by the Librarian" in g.nodes["code/shop-order"].body

    assert write(root, graph_modules(GRAPH)).updated_items == 1
