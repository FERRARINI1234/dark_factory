"""Knowledge: lint separates errors (vocabulary, broken links) from what needs curation (gaps)."""

from __future__ import annotations

from dark_factory.knowledge.graph import Graph
from dark_factory.knowledge.lint import check
from dark_factory.knowledge.note import read_note


def _graph(**notes: str) -> Graph:
    return Graph.build(read_note(t, i.replace("__", "/")) for i, t in notes.items())


def test_consistent_knowledge_is_clean() -> None:
    r = check(
        _graph(
            MAP="---\nkind: map\n---\n# Map\n\n[[business/order]]",
            business__order="---\nkind: entity\ndescription: A sale.\n---\n# Order",
        )
    )
    assert r.clean and r.gaps == 0 and r.text().startswith("Knowledge is clean")


def test_invalid_vocabulary_and_broken_link_are_errors() -> None:
    r = check(
        _graph(
            a=(
                "---\nkind: recipe\nconfidence: maybe\ndescription: x\n---\n"
                "## Relations\n- similar_to [[b]]\n- uses [[nothing]]"
            ),
            b="---\ndescription: y\n---\n# B",
        )
    )
    assert not r.clean
    text = "\n".join(r.errors)
    for expected in ("kind 'recipe'", "confidence 'maybe'", "relation 'similar_to'", "broken link uses [[nothing]]"):
        assert expected in text


def test_curation_gaps_do_not_block() -> None:
    r = check(
        _graph(
            r1="---\nkind: rule\ndescription: a\nconfidence: unconfirmed\n---\n## Relations\n- contradicts [[r2]]",
            r2="---\nkind: rule\ndescription: b\n---\n# R2",
            loose="---\nkind: pattern\n---\n# Loose",
        )
    )
    assert r.clean
    assert r.contradictions == ["`r1` contradicts `r2`"]
    assert r.unconfirmed == ["`r1` r1"]
    assert r.orphans == ["`loose`"] and r.no_description == ["`loose`"]


def test_external_regions_are_not_linted() -> None:
    g = Graph.build([read_note("[[broken]]", "kb:x/a", "kb:x")])
    assert check(g).clean
