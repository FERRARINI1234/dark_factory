"""Knowledge in memory: nodes (notes) and edges (relations), with backlinks and broken links."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from dark_factory.knowledge import sources
from dark_factory.knowledge.note import Note, read_note
from dark_factory.knowledge.sources import Document


@dataclass(frozen=True, slots=True)
class Edge:
    source: str
    kind: str
    destination: str


@dataclass(frozen=True, slots=True)
class BrokenLink:
    source: str
    kind: str
    target: str


@dataclass
class Graph:
    nodes: dict[str, Note] = field(default_factory=dict)
    outgoing: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    incoming: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    broken_links: list[BrokenLink] = field(default_factory=list)

    @classmethod
    def build(cls, notes: Iterable[Note]) -> Graph:
        g = cls()
        g.nodes = {n.id: n for n in notes}
        resolver = _Resolver(g.nodes)
        for note in g.nodes.values():
            for rel in note.relations:
                destination = resolver.resolve(rel.target, note)
                if destination is None:
                    g.broken_links.append(BrokenLink(note.id, rel.kind, rel.target))
                elif destination != note.id:
                    edge = Edge(note.id, rel.kind, destination)
                    g.outgoing[note.id].append(edge)
                    g.incoming[destination].append(edge)
        return g

    def resolver(self, target: str) -> str | None:
        return _Resolver(self.nodes).resolve(target, None)

    def degree(self, id: str) -> int:
        return len(self.outgoing.get(id, ())) + len(self.incoming.get(id, ()))

    def orphans(self) -> list[str]:
        """Knowledge notes with no links at all (maps are left out: they are roots)."""
        return sorted(
            i for i, n in self.nodes.items() if n.region == "knowledge" and n.kind != "map" and self.degree(i) == 0
        )


class _Resolver:
    """`[[business/rules/BR-0001]]` (path), `[[BR-0001]]` (name, if unique), `[[kb:dax/x]]`, `[[repo:docs/y]]`."""

    def __init__(self, nodes: dict[str, Note]) -> None:
        self.nodes = nodes
        self.lowercase = {i.lower(): i for i in nodes}
        self.by_name: dict[str, list[str]] = defaultdict(list)
        for i in nodes:
            self.by_name[i.rsplit("/", 1)[-1].lower()].append(i)

    def resolve(self, target: str, source: Note | None) -> str | None:
        target = target.strip().removesuffix(".md").strip("/")
        if target in self.nodes:
            return target
        if (exact := self.lowercase.get(target.lower())) is not None:
            return exact
        if source is not None and source.region.startswith("kb:") and ":" not in target:
            relative = f"{source.region}/{target}"
            if (in_kb := self.lowercase.get(relative.lower())) is not None:
                return in_kb
        if ":" not in target and "/" not in target:
            candidates = self.by_name.get(target.lower(), [])
            if len(candidates) == 1:
                return candidates[0]
        return None


class Knowledge:
    """Loads the sources and keeps the graph up to date. Rereads only the files that changed (mtime), and
    rereads the target repository only when the base branch commit changes."""

    def __init__(self, factory_root: Path, external_knowledge: Iterable[str] = (), base_branch: str = "main") -> None:
        self.root = factory_root
        self.kbs = tuple(Path(k).expanduser() for k in external_knowledge)
        self.base_branch = base_branch
        self._cache: dict[str, tuple[float, Note]] = {}
        self._repo_commit = ""
        self._repo_notes: list[Note] = []
        self._signature: tuple[object, ...] | None = None
        self.graph = Graph()

    def _note(self, doc: Document) -> Note:
        note = read_note(doc.text, doc.id, doc.region, doc.default_kind)
        if doc.description:
            note = replace(note, description=doc.description)
        return note

    def _from_disk(self, docs: Iterable[Document]) -> list[Note]:
        notes = []
        for doc in docs:
            mtime = doc.path.stat().st_mtime if doc.path else 0.0
            cached = self._cache.get(doc.id)
            if cached is None or cached[0] != mtime:
                cached = (mtime, self._note(doc))
                self._cache[doc.id] = cached
            notes.append(cached[1])
        return notes

    def _from_repo(self) -> list[Note]:
        commit, docs = sources.from_repo(self.root / "repo", self.base_branch)
        if commit != self._repo_commit:
            self._repo_commit = commit
            self._repo_notes = [self._note(d) for d in docs]
        return self._repo_notes

    def reload(self) -> Graph:
        """Rereads the sources. If nothing changed (same files, same mtimes, same target commit), returns the
        same graph without rebuilding it."""
        docs: list[Document] = [*sources.from_knowledge(self.root), *sources.of_agents(self.root)]
        for kb in self.kbs:
            if kb.is_dir():
                docs.extend(sources.of_kb(kb))
        notes = self._from_disk(docs)
        repo = self._from_repo()
        signature = (self._repo_commit, *((d.id, self._cache[d.id][0]) for d in docs))
        if signature == self._signature:
            return self.graph
        alive = {d.id for d in docs}
        self._cache = {k: v for k, v in self._cache.items() if k in alive}
        self._signature = signature
        self.graph = Graph.build([*notes, *repo])
        return self.graph
