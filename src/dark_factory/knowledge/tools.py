"""Rules of the knowledge MCP tools. Each method takes the caller and returns text for the LLM."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.knowledge import graphify
from dark_factory.knowledge.graph import Graph, Knowledge
from dark_factory.knowledge.lint import Report, check
from dark_factory.knowledge.query import Index, context, describe, neighbors, path
from dark_factory.knowledge.writer import InvalidWrite, KnowledgeWriter
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore


class KnowledgeRefusal(ToolError):
    """Reason returned to the LLM when a knowledge operation cannot be done."""


def _relations(text: Sequence[str] | str) -> list[tuple[str, str]]:
    """Accepts ["implemented_in code/x", ...] or a string with one relation per line."""
    lines = text.splitlines() if isinstance(text, str) else list(text)
    pairs = []
    for line in lines:
        parts = line.strip().lstrip("-* ").replace("[[", "").replace("]]", "").split(maxsplit=1)
        if len(parts) == 2:
            pairs.append((parts[0], parts[1].strip()))
        elif parts:
            raise KnowledgeRefusal(f"Relation '{line}' must be '<kind> <node>', for example 'applies_to business/x'.")
    return pairs


class KnowledgeTools:
    def __init__(self, store: FactoryStore, events: EventBus | None = None) -> None:
        self.store = store
        self.events = events
        factory = store.load_factory()
        self.knowledge = Knowledge(store.root, factory.external_knowledge, factory.base_branch)
        self.writer = KnowledgeWriter(store.root)
        self._index: Index | None = None

    def _publish(self, kind: str, **data: object) -> None:
        if self.events:
            self.events.publish(kind, **data)

    def graph(self) -> Graph:
        return self.knowledge.reload()

    def index(self) -> Index:
        graph = self.graph()
        if self._index is None or self._index.graph is not graph:
            self._index = Index(graph)
        return self._index

    def _node(self, ref: str) -> str:
        graph = self.graph()
        id = graph.resolver(ref)
        if id is None:
            suggestions = [a.id for a in self.index().search(ref, limit=3)]
            hint = f" Maybe: {', '.join(suggestions)}." if suggestions else ""
            raise KnowledgeRefusal(f"'{ref}' is not in knowledge.{hint}")
        return id

    # ---------- reading ----------
    def search(self, question: str, kind: str | None = None, region: str | None = None) -> str:
        findings = self.index().search(question, kind=kind, region=region)
        if not findings:
            return f"Nothing in knowledge about: {question}"
        lines = [
            f"- `{a.id}` ({a.kind}) {a.title}: {a.description}" + (f"\n  > {a.excerpt}" if a.excerpt else "")
            for a in findings
        ]
        return "\n".join(lines)

    def read(self, node: str) -> str:
        id = self._node(node)
        return describe(self.graph(), id, body_limit=20_000)

    def show_neighbors(self, node: str, relation: str | None = None, depth: int = 1) -> str:
        id = self._node(node)
        graph = self.graph()
        findings = neighbors(graph, id, relation=relation, depth=depth)
        if not findings:
            return f"`{id}` has no neighbors" + (f" through '{relation}'." if relation else ".")
        lines = []
        for v in findings:
            n = graph.nodes[v.id]
            edge = f"{v.via.source} {v.via.kind} → {v.via.destination}"
            lines.append(f"- [{v.distance}] `{v.id}` ({n.kind}) {n.title} · via {edge}")
        return "\n".join(lines)

    def show_path(self, source: str, target: str) -> str:
        source, destination = self._node(source), self._node(target)
        steps = path(self.graph(), source, destination)
        if steps is None:
            return f"There is no path between `{source}` and `{destination}`."
        if not steps:
            return "They are the same node."
        return "\n".join(f"{i}. `{a.source}` {a.kind} → `{a.destination}`" for i, a in enumerate(steps, 1))

    def build_context(self, topic: str) -> str:
        return context(self.index(), topic)

    def report(self) -> Report:
        factory = self.store.load_factory()
        return check(self.graph(), self.store.root / "repo", factory.base_branch)

    def gaps(self) -> str:
        return self.report().text()

    # ---------- writing ----------
    def register(
        self,
        author: str,
        kind: str,
        title: str,
        description: str,
        body: str = "",
        relations: Sequence[str] | str = (),
        sources: Sequence[str] = (),
        tags: Sequence[str] = (),
        confidence: str = "verified",
        node: str | None = None,
    ) -> str:
        try:
            id, created = self.writer.register(
                self.graph(),
                author=author,
                kind=kind,
                title=title,
                description=description,
                body=body,
                relations=_relations(relations),
                sources=sources,
                tags=tags,
                confidence=confidence,
                id=node,
            )
        except InvalidWrite as exc:
            raise KnowledgeRefusal(str(exc)) from exc
        self.store.commit(f"knowledge: {'create' if created else 'update'} {id} ({author})")
        self._publish("knowledge", action="register", no=id, by=author)
        return f"{'Created' if created else 'Updated'}: `{id}`."

    def link(self, author: str, source: str, relation: str, target: str) -> str:
        try:
            done = self.writer.link(self.graph(), source, relation, target)
        except InvalidWrite as exc:
            raise KnowledgeRefusal(str(exc)) from exc
        self.store.commit(f"knowledge: link {done} ({author})")
        self._publish("knowledge", action="link", by=author)
        return f"Linked: {done}."

    def map_code(self, author: str) -> str:
        """The code/ region from Graphify (optional). Without it, explains how to do it the native way."""
        try:
            result = graphify.map_code(self.store.root, self.store.load_factory().base_branch)
        except graphify.GraphifyUnavailable as exc:
            raise KnowledgeRefusal(str(exc)) from exc
        self.store.commit(f"knowledge: code map from Graphify ({author})")
        self._publish("knowledge", action="map_code", by=author)
        return result.text() + " Enrich the descriptions and link rules to modules with implemented_in."

    def promote(self, author: str, node: str, kb: str) -> str:
        folder = Path(kb).expanduser()
        if folder.resolve() not in {k.resolve() for k in self.knowledge.kbs}:
            raise KnowledgeRefusal(f"{kb} is not in the factory external_knowledge; add it before promoting.")
        try:
            new_id = self.writer.promote(self.graph(), node, folder)
        except InvalidWrite as exc:
            raise KnowledgeRefusal(str(exc)) from exc
        self.store.commit(f"knowledge: promote {node} to {new_id} ({author})")
        return f"Promoted: it is now `{new_id}`, and knowledge links point to it."
