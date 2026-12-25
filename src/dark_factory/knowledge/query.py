"""Knowledge navigation: search (BM25 weighted by centrality), neighbors, path and context bundle."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass

from dark_factory.knowledge.graph import Edge, Graph
from dark_factory.knowledge.note import Note

# Notes follow the factory language, so both English and Portuguese stop words are ignored.
_EN_STOP_WORDS = "a an and are as at be by for from in is it of on or the this that to with"
_PT_STOP_WORDS = "o os da do das dos de e em no na nos nas um uma para por com que se ao aos como mais ou"
STOP_WORDS = frozenset(f"{_EN_STOP_WORDS} {_PT_STOP_WORDS}".split(" "))
WEIGHTS = {"title": 3, "description": 2, "tags": 2, "body": 1}
K1, B = 1.4, 0.75
CHARS_PER_TOKEN = 4


def normalize(text: str) -> str:
    unaccented = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return unaccented.lower()


def _singular(term: str) -> str:
    """Naive plurals (English and Portuguese): orders → order, clientes → cliente. Enough to match both forms."""
    if len(term) > 4 and term.endswith("es") and term[-3] in "rlzs":
        return term[:-2]
    if len(term) > 3 and term.endswith("s") and not term.endswith("ss"):
        return term[:-1]
    return term


def terms(text: str) -> list[str]:
    raw_items = re.findall(r"[a-z0-9_]+", normalize(text))
    return [_singular(t) for t in raw_items if len(t) > 1 and t not in STOP_WORDS]


def _note_terms(n: Note) -> list[str]:
    parts = {"title": n.title, "description": n.description, "tags": " ".join(n.tags), "body": n.body}
    output: list[str] = []
    for field_name, text in parts.items():
        output.extend(terms(text) * WEIGHTS[field_name])
    output.extend(terms(n.id.replace("/", " ").replace("-", " ")))
    return output


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    title: str
    kind: str
    region: str
    description: str
    points: float
    excerpt: str


class Index:
    """BM25 index of a graph. Rebuild it when the graph changes (it is cheap)."""

    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.freq: dict[str, Counter[str]] = {i: Counter(_note_terms(n)) for i, n in graph.nodes.items()}
        self.size = {i: sum(c.values()) for i, c in self.freq.items()}
        self.mean_size = (sum(self.size.values()) / len(self.size)) if self.size else 1.0
        self.df: Counter[str] = Counter()
        for c in self.freq.values():
            self.df.update(c.keys())

    def _idf(self, term: str) -> float:
        n, df = len(self.freq), self.df.get(term, 0)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def search(
        self, question: str, *, kind: str | None = None, region: str | None = None, limit: int = 8
    ) -> list[Finding]:
        query = set(terms(question))
        if not query:
            return []
        scored: list[tuple[float, str]] = []
        for i, freq in self.freq.items():
            note = self.graph.nodes[i]
            if (kind and note.kind != kind) or (region and not note.region.startswith(region)):
                continue
            points = 0.0
            for t in query:
                f = freq.get(t, 0)
                if f:
                    points += self._idf(t) * f * (K1 + 1) / (f + K1 * (1 - B + B * self.size[i] / self.mean_size))
            if points > 0:
                scored.append((points * (1 + 0.1 * math.log1p(self.graph.degree(i))), i))
        scored.sort(key=lambda p: (-p[0], p[1]))
        return [self._finding(i, p, query) for p, i in scored[:limit]]

    def _finding(self, i: str, points: float, query: set[str]) -> Finding:
        n = self.graph.nodes[i]
        return Finding(i, n.title, n.kind, n.region, n.description, round(points, 3), _excerpt(n.body, query))


def _excerpt(body: str, query: set[str]) -> str:
    best, points = "", 0
    for line in body.splitlines():
        p = len(query & set(terms(line)))
        if p > points:
            best, points = line.strip(), p
    return best[:240]


@dataclass(frozen=True, slots=True)
class Neighbor:
    id: str
    distance: int
    via: Edge


def neighbors(graph: Graph, id: str, *, relation: str | None = None, depth: int = 1) -> list[Neighbor]:
    """Nodes up to `depth` hops from `id`, in either direction, optionally through one relation kind only."""
    depth = max(1, min(depth, 3))
    seen = {id}
    queue: deque[tuple[str, int]] = deque([(id, 0)])
    output: list[Neighbor] = []
    while queue:
        current, dist = queue.popleft()
        if dist == depth:
            continue
        edges = [*graph.outgoing.get(current, ()), *graph.incoming.get(current, ())]
        for a in edges:
            if relation and a.kind != relation:
                continue
            other = a.destination if a.source == current else a.source
            if other not in seen:
                seen.add(other)
                output.append(Neighbor(other, dist + 1, a))
                queue.append((other, dist + 1))
    return output


def path(graph: Graph, sender: str, until: str) -> list[Edge] | None:
    """The shortest path between two nodes (the edges, in the direction they were written); None if there is none."""
    if sender not in graph.nodes or until not in graph.nodes:
        return None
    previous: dict[str, tuple[str, Edge] | None] = {sender: None}
    queue: deque[str] = deque([sender])
    while queue:
        current = queue.popleft()
        if current == until:
            break
        for a in [*graph.outgoing.get(current, ()), *graph.incoming.get(current, ())]:
            other = a.destination if a.source == current else a.source
            if other not in previous:
                previous[other] = (current, a)
                queue.append(other)
    if until not in previous:
        return None
    steps: list[Edge] = []
    node = until
    while (step := previous[node]) is not None:
        node, edge = step
        steps.append(edge)
    return list(reversed(steps))


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def describe(graph: Graph, id: str, *, body: bool = True, body_limit: int = 1200) -> str:
    n = graph.nodes[id]
    head = f"## {n.title}\n`{id}` · {n.kind} · {n.confidence}" + (" · read-only" if n.read_only else "")
    parts = [head]
    if n.description:
        parts.append(n.description)
    exits = [f"- {a.kind} → `{a.destination}`" for a in graph.outgoing.get(id, ()) if a.kind != "mentions"]
    enters = [f"- `{a.source}` {a.kind} →" for a in graph.incoming.get(id, ()) if a.kind != "mentions"]
    if exits or enters:
        parts.append("Relations:\n" + "\n".join([*exits, *enters]))
    if n.sources:
        parts.append("Sources: " + ", ".join(n.sources))
    if body and n.body.strip():
        text = n.body.strip()
        parts.append(text if len(text) <= body_limit else text[:body_limit] + " […]")
    return "\n\n".join(parts)


def context(index: Index, topic: str, *, token_limit: int = 3000) -> str:
    """Bundle for "before you start": the search hits and the direct neighbors of the top 3, up to the limit."""
    findings = index.search(topic, limit=6)
    if not findings:
        return f"Nothing in knowledge about: {topic}"
    order = [a.id for a in findings]
    for a in findings[:3]:
        for v in neighbors(index.graph, a.id):
            if v.id not in order:
                order.append(v.id)
    blocks: list[str] = []
    used = 0
    remaining: list[str] = []
    for i in order:
        block = describe(index.graph, i, body=i in order[:3])
        if used + tokens(block) > token_limit:
            remaining.append(i)
            continue
        blocks.append(block)
        used += tokens(block)
    if remaining:
        blocks.append("Also related (use knowledge_read): " + ", ".join(f"`{i}`" for i in remaining))
    return f"# Knowledge: {topic}\n\n" + "\n\n---\n\n".join(blocks)
