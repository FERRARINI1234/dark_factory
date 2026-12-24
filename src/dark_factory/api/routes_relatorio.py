"""Relatório de entregas por período: specs, pull requests, primeira revisão, tempo e custo."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Response

from dark_factory.admin.relatorio import Periodo, csv_do_relatorio, ler_relatorio, markdown_do_relatorio, periodo_de
from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import agora

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]


def _periodo(desde: str | None, ate: str | None, fuso: str | None) -> Periodo:
    try:
        return periodo_de(desde, ate, agora(), _fuso(fuso))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _fuso(nome: str | None) -> ZoneInfo | None:
    if not nome:
        return None
    try:
        return ZoneInfo(nome)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"fuso desconhecido: {nome!r} (use um nome IANA, como America/Sao_Paulo)") from None


@router.get("/relatorio")
async def relatorio(
    orq: Orq, desde: str | None = None, ate: str | None = None, fuso: str | None = None
) -> dict[str, Any]:
    """`desde`: 7d, 30d, 90d ou data ISO (vazio: tudo); `ate`: data ISO (vazio: agora); `fuso`: nome IANA de quem
    pede, para as datas sem hora e as semanas (vazio: o da máquina)."""
    return await asyncio.to_thread(ler_relatorio, orq.store, _periodo(desde, ate, fuso), agora())


@router.get("/relatorio.csv")
async def relatorio_csv(
    orq: Orq, desde: str | None = None, ate: str | None = None, fuso: str | None = None
) -> Response:
    d = await asyncio.to_thread(ler_relatorio, orq.store, _periodo(desde, ate, fuso), agora())
    # BOM: sem ele, o Excel abre o CSV como latin-1 e estraga os acentos dos títulos
    return _anexo("\ufeff" + csv_do_relatorio(d), "text/csv", "relatorio.csv")


@router.get("/relatorio.md")
async def relatorio_md(orq: Orq, desde: str | None = None, ate: str | None = None, fuso: str | None = None) -> Response:
    d = await asyncio.to_thread(ler_relatorio, orq.store, _periodo(desde, ate, fuso), agora())
    fabrica = await asyncio.to_thread(orq.store.carregar_fabrica)
    return _anexo(markdown_do_relatorio(d, fabrica.nome), "text/markdown", "relatorio.md")


def _anexo(texto: str, tipo: str, nome: str) -> Response:
    return Response(
        texto, media_type=f"{tipo}; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{nome}"'}
    )
