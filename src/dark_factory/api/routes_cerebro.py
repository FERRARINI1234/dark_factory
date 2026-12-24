"""O cérebro da fábrica para a aba Cérebro da UI: grafo, nó, busca e lacunas."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador

router = APIRouter(prefix="/api/cerebro")
Orq = Annotated[Orquestrador, Depends(orquestrador)]
LIMITE_NOS = 600


@router.get("/grafo")
async def grafo(orq: Orq, regiao: str | None = None) -> dict[str, Any]:
    """Nós e arestas. Acima de LIMITE_NOS, ficam os mais ligados (o cérebro primeiro)."""
    g = orq.ferramentas.cerebro.grafo()
    nos = [n for n in g.nos.values() if regiao is None or n.regiao == regiao or n.regiao.startswith(f"{regiao}:")]
    nos.sort(key=lambda n: (n.regiao != "cerebro", -g.grau(n.id), n.id))
    cortado = len(nos) > LIMITE_NOS
    ids = {n.id for n in nos[:LIMITE_NOS]}
    return {
        "nos": [
            {"id": n.id, "titulo": n.titulo, "tipo": n.tipo, "regiao": n.regiao, "grau": g.grau(n.id)}
            for n in nos[:LIMITE_NOS]
        ],
        "arestas": [
            {"origem": a.origem, "tipo": a.tipo, "destino": a.destino}
            for origem in ids
            for a in g.saida.get(origem, ())
            if a.destino in ids
        ],
        "total": len(nos),
        "cortado": cortado,
        "quebrados": len(g.quebrados),
    }


@router.get("/no")
async def no(orq: Orq, id: str) -> dict[str, Any]:
    g = orq.ferramentas.cerebro.grafo()
    alvo = g.resolver(id)
    if alvo is None:
        raise HTTPException(404, f"'{id}' não existe no cérebro")
    n = g.nos[alvo]
    return {
        "id": n.id,
        "titulo": n.titulo,
        "tipo": n.tipo,
        "regiao": n.regiao,
        "descricao": n.descricao,
        "corpo": n.corpo,
        "tags": list(n.tags),
        "fontes": list(n.fontes),
        "confianca": n.confianca,
        "atualizado_em": n.atualizado_em,
        "autor": n.autor,
        "somente_leitura": n.somente_leitura,
        "saida": [{"tipo": a.tipo, "id": a.destino, "titulo": g.nos[a.destino].titulo} for a in g.saida.get(alvo, ())],
        "entrada": [
            {"tipo": a.tipo, "id": a.origem, "titulo": g.nos[a.origem].titulo} for a in g.entrada.get(alvo, ())
        ],
    }


@router.get("/busca")
async def busca(orq: Orq, q: str, tipo: str | None = None, regiao: str | None = None) -> list[dict[str, Any]]:
    achados = orq.ferramentas.cerebro.indice().buscar(q, tipo=tipo, regiao=regiao, limite=20)
    return [
        {
            "id": a.id,
            "titulo": a.titulo,
            "tipo": a.tipo,
            "regiao": a.regiao,
            "descricao": a.descricao,
            "trecho": a.trecho,
        }
        for a in achados
    ]


@router.get("/lacunas")
async def lacunas(orq: Orq) -> dict[str, Any]:
    r = orq.ferramentas.cerebro.relatorio()
    return {
        "limpo": r.limpo,
        "erros": r.erros,
        "contradicoes": r.contradicoes,
        "vencidas": r.vencidas,
        "a_confirmar": r.a_confirmar,
        "orfaos": r.orfaos,
        "sem_descricao": r.sem_descricao,
        "texto": r.texto(),
    }
