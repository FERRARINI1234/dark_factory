"""Knowledge health: what blocks (errors) and what needs curation (gaps)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dark_factory.knowledge.graph import Graph
from dark_factory.knowledge.taxonomy import CONFIDENCES, RELATIONS, TYPES


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    """Block the checks: a broken link, or a kind, confidence or relation outside the vocabulary."""
    orphans: list[str] = field(default_factory=list)
    unconfirmed: list[str] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    no_description: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.errors

    @property
    def gaps(self) -> int:
        return sum(
            len(x) for x in (self.orphans, self.unconfirmed, self.contradictions, self.expired, self.no_description)
        )

    def text(self) -> str:
        sections = [
            ("Errors (block the checks)", self.errors),
            ("Contradictions (decide with the owner)", self.contradictions),
            ("Source changed after the note (review)", self.expired),
            ("Unconfirmed", self.unconfirmed),
            ("Orphans (no links at all)", self.orphans),
            ("No description", self.no_description),
        ]
        parts = [f"## {title}\n" + "\n".join(f"- {i}" for i in items) for title, items in sections if items]
        return "\n\n".join(parts) if parts else "Knowledge is clean: no errors and no gaps."


def _last_change(repo_bare: Path, branch: str, path: str) -> str | None:
    r = subprocess.run(
        ["git", "-C", str(repo_bare), "log", "-1", "--format=%cs", branch, "--", path],
        capture_output=True,
        text=True,
        check=False,
    )
    return r.stdout.strip() or None


def check(graph: Graph, repo_bare: Path | None = None, branch: str = "main") -> Report:
    r = Report()
    for q in graph.broken_links:
        if graph.nodes[q.source].region == "knowledge":
            r.errors.append(f"`{q.source}`: broken link {q.kind} [[{q.target}]]")
    for id, n in sorted(graph.nodes.items()):
        if n.region != "knowledge":
            continue
        if n.kind not in TYPES:
            r.errors.append(f"`{id}`: kind '{n.kind}' is not in the vocabulary")
        if n.confidence not in CONFIDENCES:
            r.errors.append(f"`{id}`: confidence '{n.confidence}' is not in the vocabulary")
        for rel in n.relations:
            if rel.kind not in RELATIONS:
                r.errors.append(f"`{id}`: relation '{rel.kind}' is not in the vocabulary")
        if n.confidence == "unconfirmed":
            r.unconfirmed.append(f"`{id}` {n.title}")
        if not n.description and n.kind != "map":
            r.no_description.append(f"`{id}`")
        for a in graph.outgoing.get(id, ()):
            if a.kind == "contradicts":
                r.contradictions.append(f"`{id}` contradicts `{a.destination}`")
        if repo_bare is not None and n.updated_at:
            for source in n.sources:
                if source.startswith("repo:"):
                    path = source.removeprefix("repo:").split("#", 1)[0]
                    changed = _last_change(repo_bare, branch, path)
                    if changed and changed > n.updated_at[:10]:
                        r.expired.append(f"`{id}`: {path} changed on {changed}, note from {n.updated_at[:10]}")
    r.orphans = [f"`{i}`" for i in graph.orphans()]
    return r
