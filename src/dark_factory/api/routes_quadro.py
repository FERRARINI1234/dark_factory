"""Quadro de tarefas: só leitura. Quem muda o status de uma tarefa é o fluxo, nunca o quadro."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from dark_factory.admin.quadro import cartao_da_tarefa, ler_quadro
from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import NaoEncontrado, agora
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo, descrever

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]


@router.get("/quadro")
async def quadro(orq: Orq) -> dict[str, Any]:
    """Todas as tarefas das specs abertas, por status, com tempo na coluna, gate rodando e o que está parado."""
    em_curso = orq.gates_em_curso.agora()  # cópia feita no laço; a leitura dos arquivos vai para uma thread
    quadro = await asyncio.to_thread(ler_quadro, orq.store, em_curso, agora(), orq.em_turno())
    return quadro.como_dict()


@router.get("/specs/{spec_id}/tarefas/{tarefa_id}")
async def tarefa(orq: Orq, spec_id: str, tarefa_id: str) -> dict[str, Any]:
    """Uma tarefa para a gaveta do quadro: o cartão, o corpo e o histórico dela na linha do tempo."""
    spec_id, tarefa_id = spec_id.upper(), tarefa_id.upper()
    try:
        orq.store.obter_spec(spec_id)
        t = orq.store.obter_tarefa(spec_id, tarefa_id)
    except NaoEncontrado as exc:
        raise HTTPException(404, f"tarefa {spec_id}/{tarefa_id} não existe") from exc
    cartao = await asyncio.to_thread(
        cartao_da_tarefa, orq.store, orq.gates_em_curso.agora(), t, agora(), orq.em_turno()
    )
    nomes = {p.uuid: p.nome for p in orq.store.listar_personas()}
    eventos = sorted(
        (ev for ev in LinhaDoTempo(orq.store.runtime).da_spec(spec_id) if ev.get("tarefa") == tarefa_id),
        key=lambda e: e["em"],
    )
    return {
        **cartao.como_dict(),
        "corpo": t.corpo,
        "depende_de": list(t.depende_de),
        "commit": t.commit,
        "eventos": [{"em": ev["em"], "tipo": ev["tipo"], "texto": descrever(ev, nomes)} for ev in eventos],
    }
