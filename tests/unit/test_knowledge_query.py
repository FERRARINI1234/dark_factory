"""Knowledge: search, neighbors, path and the context bundle with a token limit."""

from __future__ import annotations

from dark_factory.knowledge.graph import Graph
from dark_factory.knowledge.note import read_note
from dark_factory.knowledge.query import Index, context, neighbors, path, tokens

NOTES = {
    "business/rules/BR-0001": (
        "---\nkind: rule\ntitle: Volume discount\ndescription: Orders above 100 units get 5% off.\n"
        "tags: [pricing]\n---\nApplies to wholesale.\n\n## Relations\n- applies_to [[business/entities/order]]\n"
        "- implemented_in [[code/sales-pricing]]\n"
    ),
    "business/entities/order": "---\nkind: entity\n---\n# Order\n\nHeader and items of a sale.\n",
    "code/sales-pricing": (
        "---\nkind: module\n---\n# sales/pricing.py\n\nComputes the final pricing.\n\n## Relations\n"
        "- tested_by [[code/tests-pricing]]\n"
    ),
    "code/tests-pricing": "---\nkind: module\n---\n# tests/test_pricing.py\n",
    "operations/deploy": "# Deploy\n\nShips the API with make deploy.\n",
    "patterns/names": "# Names\n\nFunctions in snake_case. No conjunctions in names.\n",
}


def _graph() -> Graph:
    return Graph.build(read_note(t, i) for i, t in NOTES.items())


def test_search_finds_the_rare_term_ignoring_accents_and_case() -> None:
    findings = Index(_graph()).search("WHOLESÁLE pricing")
    assert findings[0].id == "business/rules/BR-0001"
    assert "wholesale" in findings[0].excerpt


def test_search_filters_by_kind_and_region() -> None:
    index = Index(_graph())
    assert index.search("computes pricing", kind="module")[0].id == "code/sales-pricing"
    assert {a.kind for a in index.search("pricing", kind="module")} == {"module"}
    assert index.search("deploy", region="business") == []


def test_search_without_useful_terms_returns_nothing() -> None:
    assert Index(_graph()).search("of the a") == []


def test_centrality_breaks_ties_in_favor_of_the_most_linked_node() -> None:
    g = Graph.build(
        [
            read_note("# Customer\n\nregistration", "hub"),
            read_note("# Customer\n\nregistration", "loose"),
            read_note("[[hub]]", "x"),
            read_note("[[hub]]", "y"),
        ]
    )
    assert [a.id for a in Index(g).search("customer registration")][:2] == ["hub", "loose"]


def test_neighbors_in_either_direction_by_depth_and_by_relation() -> None:
    g = _graph()
    one = {v.id for v in neighbors(g, "code/sales-pricing")}
    assert one == {"business/rules/BR-0001", "code/tests-pricing"}
    two = {v.id: v.distance for v in neighbors(g, "code/tests-pricing", depth=2)}
    assert two == {"code/sales-pricing": 1, "business/rules/BR-0001": 2}
    only_applies = [v.id for v in neighbors(g, "business/rules/BR-0001", relation="applies_to")]
    assert only_applies == ["business/entities/order"]


def test_shortest_path_from_rule_to_test() -> None:
    steps = path(_graph(), "business/entities/order", "code/tests-pricing")
    assert steps is not None
    assert [a.kind for a in steps] == ["applies_to", "implemented_in", "tested_by"]
    assert path(_graph(), "operations/deploy", "patterns/names") is None


def test_context_brings_findings_and_neighbors_within_the_limit() -> None:
    text = context(Index(_graph()), "pricing discount")
    assert "Volume discount" in text and "`code/sales-pricing`" in text
    assert "implemented_in → `code/sales-pricing`" in text

    short = context(Index(_graph()), "pricing discount", token_limit=60)
    assert tokens(short) < 120
    assert "Also related" in short


def test_context_without_findings_says_there_is_nothing() -> None:
    assert context(Index(_graph()), "kubernetes").startswith("Nothing in knowledge")
