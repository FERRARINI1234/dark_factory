"""Knowledge: the note format (front matter + typed relations) and the graph built from the notes."""

from __future__ import annotations

import os
import time
from pathlib import Path

from dark_factory.knowledge.graph import Graph, Knowledge
from dark_factory.knowledge.note import Relation, read_note
from tests.support.knowledge import note

RULE = """---
kind: rule
title: Volume discount
description: Orders above 100 units get 5% off.
tags: [sales, pricing]
sources: [repo:src/pricing.py#L40]
confidence: inferred
---
Applies to wholesale. See also [[glossary]].

## Relations
- applies_to [[business/entities/order]]
- decided_in [[ADR-0004-pricing|the pricing ADR]]
- contradicts [[BR-0002]]

## Examples
Buying 150 units: [[business/metrics/average-ticket]].
"""


def test_note_reads_front_matter_and_separates_typed_relations_from_loose_links() -> None:
    n = read_note(RULE, "business/rules/BR-0001")
    assert (n.kind, n.title, n.confidence) == ("rule", "Volume discount", "inferred")
    assert n.tags == ("sales", "pricing") and n.sources == ("repo:src/pricing.py#L40",)
    assert n.relations == (
        Relation("applies_to", "business/entities/order"),
        Relation("decided_in", "ADR-0004-pricing"),
        Relation("contradicts", "BR-0002"),
        Relation("mentions", "glossary"),
        Relation("mentions", "business/metrics/average-ticket"),
    )


def test_note_without_front_matter_takes_title_and_description_from_body() -> None:
    n = read_note("# API deploy\n\nShip it with `make deploy`.\n\n- step 1\n", "operations/deploy")
    assert (n.kind, n.title, n.description) == ("note", "API deploy", "Ship it with `make deploy`.")
    assert not n.read_only


def _graph(*notes: tuple[str, str]) -> Graph:
    return Graph.build(read_note(text, id) for id, text in notes)


def test_graph_resolves_path_unique_name_and_case_and_records_backlinks() -> None:
    g = _graph(
        ("business/rules/BR-0001", RULE),
        ("business/entities/order", "# Order"),
        ("architecture/decisions/ADR-0004-pricing", "# Pricing"),
        ("business/rules/BR-0002", "# Fixed price"),
        ("business/glossary", "# Glossary"),
        ("business/metrics/average-ticket", "# Ticket"),
    )
    assert not g.broken_links
    destinations = {(a.kind, a.destination) for a in g.outgoing["business/rules/BR-0001"]}
    assert ("decided_in", "architecture/decisions/ADR-0004-pricing") in destinations
    assert ("contradicts", "business/rules/BR-0002") in destinations
    assert [a.source for a in g.incoming["business/entities/order"]] == ["business/rules/BR-0001"]


def test_graph_reports_broken_links_and_ambiguous_names() -> None:
    g = _graph(
        ("a/x", "See [[missing]] and [[dup]]."),
        ("b/dup", "# 1"),
        ("c/dup", "# 2"),
    )
    assert {q.target for q in g.broken_links} == {"missing", "dup"}


def test_orphans_are_unlinked_knowledge_notes_except_maps() -> None:
    g = _graph(("MAP", "---\nkind: map\n---\n# Map"), ("loose", "# Loose"), ("a", "[[b]]"), ("b", "# B"))
    assert g.orphans() == ["loose"]


def test_knowledge_reads_notes_agents_and_external_knowledge_base_in_domain_layout(tmp_path: Path) -> None:
    fac = tmp_path / "fac"
    note(fac, "MAP", "# Project\n\n- [[business/rules/BR-0001]]\n", kind="map")
    note(fac, "business/rules/BR-0001", "Uses [[kb:dax/concepts/calculate]].", kind="rule", title="Rule 1")
    (fac / "agents" / "sofia").mkdir(parents=True)
    (fac / "agents" / "sofia" / "AGENT.md").write_text("---\nname: Sofia\ntitle: Supervisor\n---\nCoordinates.\n")
    kb = tmp_path / "DAX"
    (kb / "concepts").mkdir(parents=True)
    (kb / "_domain.yaml").write_text("description: The Power BI DAX language\n")
    (kb / "index.md").write_text("# DAX\n\nSee [[concepts/calculate]].\n")
    (kb / "concepts" / "calculate.md").write_text("# CALCULATE\n\nChanges the filter context.\n")

    g = Knowledge(fac, [str(kb)]).reload()

    assert set(g.nodes) == {
        "MAP",
        "business/rules/BR-0001",
        "agents/sofia",
        "kb:dax/index",
        "kb:dax/concepts/calculate",
    }
    assert g.nodes["agents/sofia"].kind == "agent" and g.nodes["agents/sofia"].title == "Sofia (Supervisor)"
    assert g.nodes["kb:dax/index"].description == "The Power BI DAX language"
    assert g.nodes["kb:dax/index"].read_only
    assert not g.broken_links  # the relative link inside the knowledge base resolves to kb:dax/concepts/calculate
    assert [a.destination for a in g.outgoing["kb:dax/index"]] == ["kb:dax/concepts/calculate"]


def test_reload_rereads_only_the_changed_file(tmp_path: Path) -> None:
    fac = tmp_path / "fac"
    a = note(fac, "a", "# Old A")
    note(fac, "b", "# B")
    c = Knowledge(fac)
    before = c.reload()
    b_before = before.nodes["b"]

    a.write_text("# New A\n\n[[b]]")
    os.utime(a, (time.time() + 5, time.time() + 5))
    after = c.reload()

    assert after.nodes["a"].title == "New A"
    assert after.nodes["b"] is b_before  # not reread
    assert [x.source for x in after.incoming["b"]] == ["a"]


def test_knowledge_with_a_thousand_notes_builds_in_under_a_second(tmp_path: Path) -> None:
    fac = tmp_path / "fac"
    for i in range(1000):
        note(fac, f"notes/n{i}", f"# Note {i}\n\n[[notes/n{(i + 1) % 1000}]] and [[notes/n{(i * 7) % 1000}]]")
    start = time.perf_counter()
    g = Knowledge(fac).reload()
    assert len(g.nodes) == 1000 and not g.broken_links
    assert time.perf_counter() - start < 1.0
