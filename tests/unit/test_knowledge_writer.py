"""Knowledge: save and update notes, link nodes, refuse what breaks the vocabulary and promote to a shared base."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.knowledge.graph import Knowledge
from dark_factory.knowledge.writer import InvalidWrite, KnowledgeWriter
from tests.support.knowledge import note


@pytest.fixture
def fac(tmp_path: Path) -> Path:
    root = tmp_path / "fac"
    note(root, "business/entities/order", "# Order", kind="entity")
    note(root, "code/sales-pricing", "# sales/pricing.py", kind="module")
    return root


def test_save_creates_the_note_in_its_taxonomy_folder_with_resolved_relations(fac: Path) -> None:
    c = Knowledge(fac)
    id, created = KnowledgeWriter(fac).register(
        c.reload(),
        author="Sofia",
        kind="rule",
        title="Volume discount",
        description="Above 100 units, 5% off.",
        relations=[("applies_to", "order"), ("implemented_in", "code/sales-pricing")],
        sources=["repo:src/pricing.py#L40"],
        confidence="inferred",
    )
    assert (id, created) == ("business/rules/volume-discount", True)
    g = c.reload()
    n = g.nodes[id]
    assert (n.kind, n.confidence, n.author, n.sources) == ("rule", "inferred", "Sofia", ("repo:src/pricing.py#L40",))
    assert {(a.kind, a.destination) for a in g.outgoing[id]} == {
        ("applies_to", "business/entities/order"),
        ("implemented_in", "code/sales-pricing"),
    }


def test_saving_again_updates_and_keeps_the_old_relations(fac: Path) -> None:
    c, e = Knowledge(fac), KnowledgeWriter(fac)
    id, _ = e.register(
        c.reload(), author="a", kind="rule", title="R", description="v1", relations=[("applies_to", "order")]
    )
    _, created = e.register(
        c.reload(),
        author="b",
        kind="rule",
        title="R",
        description="v2",
        body="New text.",
        relations=[("implemented_in", "code/sales-pricing")],
    )
    g = c.reload()
    assert not created and g.nodes[id].description == "v2" and "New text." in g.nodes[id].body
    assert len(g.outgoing[id]) == 2


@pytest.mark.parametrize(
    ("field_name", "value", "error"),
    [
        ("kind", "recipe", "kind 'recipe'"),
        ("confidence", "maybe", "confidence"),
        ("relations", [("similar_to", "order")], "relation 'similar_to'"),
        ("relations", [("uses", "does-not-exist")], "'does-not-exist' is not in knowledge"),
    ],
)
def test_save_refuses_what_breaks_the_vocabulary_or_points_nowhere(
    fac: Path, field_name: str, value: object, error: str
) -> None:
    args: dict[str, object] = {"kind": "rule", "confidence": "verified", "relations": []}
    args[field_name] = value
    with pytest.raises(InvalidWrite, match=error):
        KnowledgeWriter(fac).register(Knowledge(fac).reload(), author="a", title="X", description="d", **args)  # type: ignore[arg-type]


def test_link_adds_the_relation_only_once(fac: Path) -> None:
    c, e = Knowledge(fac), KnowledgeWriter(fac)
    e.link(c.reload(), "code/sales-pricing", "uses", "order")
    e.link(c.reload(), "code/sales-pricing", "uses", "order")
    g = c.reload()
    assert [(a.kind, a.destination) for a in g.outgoing["code/sales-pricing"]] == [("uses", "business/entities/order")]


def test_external_region_is_read_only(tmp_path: Path, fac: Path) -> None:
    kb = tmp_path / "shared"
    kb.mkdir()
    (kb / "pattern.md").write_text("# Company pattern\n")
    c, e = Knowledge(fac, [str(kb)]), KnowledgeWriter(fac)
    with pytest.raises(InvalidWrite, match="read-only"):
        e.link(c.reload(), "kb:shared/pattern", "uses", "order")
    e.link(c.reload(), "order", "example_of", "kb:shared/pattern")  # linking TO the external region is allowed


def test_promote_moves_to_the_knowledge_base_and_rewrites_the_links(tmp_path: Path, fac: Path) -> None:
    kb = tmp_path / "Shared"
    note(fac, "patterns/names", "# Names\n\nsnake_case.", kind="pattern")
    note(fac, "code/sales-pricing", "# pricing\n\nFollows [[patterns/names]] and [[names]].", kind="module")
    c, e = Knowledge(fac, [str(kb)]), KnowledgeWriter(fac)

    new_id = e.promote(c.reload(), "patterns/names", kb)

    assert new_id == "kb:shared/names"
    assert (kb / "names.md").exists() and not (fac / "knowledge" / "patterns" / "names.md").exists()
    g = c.reload()
    assert not g.broken_links
    assert {a.destination for a in g.outgoing["code/sales-pricing"]} == {"kb:shared/names"}
