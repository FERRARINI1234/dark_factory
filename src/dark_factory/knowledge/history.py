"""Knowledge lifecycle: the history note of each merged spec and the empty-knowledge warning."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dark_factory.knowledge.graph import Graph, Knowledge
from dark_factory.knowledge.writer import KnowledgeWriter
from dark_factory.store.frontmatter_io import write_md

EMPTY_KNOWLEDGE_WARNING = (
    "The project knowledge is still empty. Build it before planning: create a task for the Librarian "
    "(role librarian; hire one if there is none) with the knowledge-map-code skill, or write a minimal "
    "map yourself (MAP, components, glossary) with knowledge_save."
)

GOAL_HEADINGS = ("## Goal",)


def empty_knowledge(graph: Graph) -> bool:
    """Only the MAP (or nothing) in the knowledge region: it still needs its bootstrap."""
    return not any(n.region == "knowledge" and n.kind != "map" for n in graph.nodes.values())


def spec_goal(body: str) -> str:
    """The `## Goal` section of the spec body, or its first paragraph."""
    text = body.strip()
    for heading in GOAL_HEADINGS:
        marker = text.find(heading)
        if marker >= 0:
            rest = text[marker + len(heading) :].lstrip("\n")
            end = rest.find("\n## ")
            return (rest[:end] if end >= 0 else rest).strip()
    return text.split("\n\n", 1)[0].lstrip("# ").strip()


@dataclass(frozen=True, slots=True)
class Delivery:
    spec_id: str
    title: str
    goal: str
    tasks: Sequence[str]
    files: Sequence[str]
    pr_url: str | None
    milestones: Sequence[str] = ()
    """How it went, from the spec timeline: returns, checks, QA, reviews, stuck agents and cost."""
    commits: Mapping[str, Sequence[str]] = field(default_factory=dict)
    """Task → shas of the commits that implemented it (the trace), to find later where X was done."""
    merge_sha: str | None = None
    squashed: bool = False
    """The host squashed or rebased the PR: the task commits are not in the base branch, only in the PR."""


def _touched_nodes(graph: Graph, files: Sequence[str]) -> list[str]:
    """Knowledge nodes whose source is one of the changed files, plus changed repository docs."""
    changed = set(files)
    touched: list[str] = []
    for id, n in sorted(graph.nodes.items()):
        if n.region == "repo":
            if any(f"repo:{a.removesuffix('.md')}" == id for a in changed):
                touched.append(id)
            continue
        if n.region != "knowledge" or n.kind in ("map", "spec"):
            continue
        paths = {f.removeprefix("repo:").split("#", 1)[0] for f in n.sources if f.startswith("repo:")}
        if paths & changed:
            touched.append(id)
    return touched


def _task_with_commit(task: str, commits: Mapping[str, Sequence[str]]) -> str:
    """`T-01 Title` gets the commit it was done in: `T-01 Title · commit abc1234def0`."""
    shas = commits.get(task.split(" ", 1)[0], ())
    return f"- {task}" + (" · commit " + ", ".join(f"`{s[:12]}`" for s in shas) if shas else "")


def _pr_line(delivery: Delivery) -> list[str]:
    if not delivery.pr_url:
        return []
    merge = f" (merge `{delivery.merge_sha[:12]}`)" if delivery.merge_sha else ""
    squash = (
        ["The host squashed the PR on merge: the task commits above are kept in the PR."] if delivery.squashed else []
    )
    return ["", f"PR: {delivery.pr_url}{merge}", *squash]


def record_delivery(factory_root: Path, graph: Graph, delivery: Delivery) -> tuple[str, list[str]]:
    """Writes history/<spec>.md and links every knowledge node the spec touched to it with `changed_in`.
    Returns (note id, touched nodes)."""
    id = f"history/{delivery.spec_id.lower()}"
    touched = _touched_nodes(graph, delivery.files)
    lines = [
        f"# {delivery.spec_id}: {delivery.title}",
        "",
        delivery.goal.strip() or "(no goal recorded)",
        "",
        "## Tasks",
        *(_task_with_commit(t, delivery.commits) for t in delivery.tasks),
        *_pr_line(delivery),
        "",
        "## Changed files",
        *(f"- `{a}`" for a in delivery.files[:200]),
    ]
    if len(delivery.files) > 200:
        lines.append(f"- … and {len(delivery.files) - 200} more")
    if delivery.milestones:
        lines += ["", "## How it went", *(f"- {m}" for m in delivery.milestones)]
    if touched:
        lines += ["", "## Touched nodes", *(f"- [[{t}]]" for t in touched)]
    meta = {
        "kind": "spec",
        "title": f"{delivery.spec_id}: {delivery.title}",
        "description": (delivery.goal.strip().splitlines() or [delivery.title])[0][:200],
        "sources": [f"spec:{delivery.spec_id}", *([delivery.pr_url] if delivery.pr_url else [])],
        "updated_at": date.today().isoformat(),
        "author": "dark_factory",
    }
    writer = KnowledgeWriter(factory_root)
    write_md(writer.path(id), meta, "\n".join(lines) + "\n")
    new_graph = Knowledge(factory_root).reload()
    for node in touched:
        if new_graph.nodes[node].region == "knowledge":
            writer.link(new_graph, node, "changed_in", id)
    return id, touched
