"""Factory knowledge for the Knowledge tab of the UI: graph, node, search and gaps."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.api.deps import orchestrator
from dark_factory.orchestrator.runtime import Orchestrator

router = APIRouter(prefix="/api/knowledge")
Orch = Annotated[Orchestrator, Depends(orchestrator)]
NODE_LIMIT = 600


@router.get("/graph")
async def graph(orch: Orch, region: str | None = None) -> dict[str, Any]:
    """Nodes and edges. Above NODE_LIMIT, the most linked nodes are kept (knowledge notes first)."""
    g = orch.tools.knowledge.graph()
    nodes = [n for n in g.nodes.values() if region is None or n.region == region or n.region.startswith(f"{region}:")]
    nodes.sort(key=lambda n: (n.region != "knowledge", -g.degree(n.id), n.id))
    cut = len(nodes) > NODE_LIMIT
    ids = {n.id for n in nodes[:NODE_LIMIT]}
    return {
        "nodes": [
            {"id": n.id, "title": n.title, "kind": n.kind, "region": n.region, "degree": g.degree(n.id)}
            for n in nodes[:NODE_LIMIT]
        ],
        "edges": [
            {"source": a.source, "kind": a.kind, "destination": a.destination}
            for source in ids
            for a in g.outgoing.get(source, ())
            if a.destination in ids
        ],
        "total": len(nodes),
        "cut": cut,
        "broken_links": len(g.broken_links),
    }


@router.get("/node")
async def node(orch: Orch, id: str) -> dict[str, Any]:
    g = orch.tools.knowledge.graph()
    target = g.resolver(id)
    if target is None:
        raise HTTPException(404, f"'{id}' is not in knowledge")
    n = g.nodes[target]
    return {
        "id": n.id,
        "title": n.title,
        "kind": n.kind,
        "region": n.region,
        "description": n.description,
        "body": n.body,
        "tags": list(n.tags),
        "sources": list(n.sources),
        "confidence": n.confidence,
        "updated_at": n.updated_at,
        "author": n.author,
        "read_only": n.read_only,
        "outgoing": [
            {"kind": a.kind, "id": a.destination, "title": g.nodes[a.destination].title}
            for a in g.outgoing.get(target, ())
        ],
        "incoming": [
            {"kind": a.kind, "id": a.source, "title": g.nodes[a.source].title} for a in g.incoming.get(target, ())
        ],
    }


@router.get("/search")
async def search_result(orch: Orch, q: str, kind: str | None = None, region: str | None = None) -> list[dict[str, Any]]:
    findings = orch.tools.knowledge.index().search(q, kind=kind, region=region, limit=20)
    return [
        {
            "id": a.id,
            "title": a.title,
            "kind": a.kind,
            "region": a.region,
            "description": a.description,
            "excerpt": a.excerpt,
        }
        for a in findings
    ]


@router.get("/gaps")
async def gaps(orch: Orch) -> dict[str, Any]:
    r = orch.tools.knowledge.report()
    return {
        "clean": r.clean,
        "errors": r.errors,
        "contradictions": r.contradictions,
        "expired": r.expired,
        "unconfirmed": r.unconfirmed,
        "orphans": r.orphans,
        "no_description": r.no_description,
        "text": r.text(),
    }
