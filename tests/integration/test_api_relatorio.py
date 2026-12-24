"""Relatório pela API, sobre o fluxo real (bancada): os números de cada spec batem com o Lineage dela."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from dark_factory.api.app import criar_app
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo
from tests.support.bancada import Bancada
from tests.support.orquestracao import MontarCena, eco


@pytest.fixture
async def b(bancada: Bancada) -> Bancada:
    """SPEC-001 e SPEC-002 mergeadas (a 2ª com um pedido de mudança antes), SPEC-003 aberta."""
    bancada.fluxo.eventos.ouvir(LinhaDoTempo(bancada.store.runtime).gravar)
    um = bancada.spec("Exportar CSV")
    await bancada.executar(um, bancada.tarefa(um, "Serviço"), "servico.py", "x = 1\n")
    await bancada.f.revisar_pr(bancada.otto, um, "aprovar", "ok")
    dois = bancada.spec("Busca")
    await bancada.executar(dois, bancada.tarefa(dois, "Índice"), "indice.py", "i = 1\n")
    await bancada.f.revisar_pr(bancada.otto, dois, "pedir_mudancas", "faltou teste")
    await bancada.executar(dois, bancada.tarefa(dois, "Teste do índice"), "test_indice.py", "t = 1\n")
    await bancada.f.revisar_pr(bancada.otto, dois, "aprovar", "ok")
    bancada.spec("Aberta")
    return bancada


@pytest.fixture
def orq(b: Bancada, montar_cena: MontarCena) -> Orquestrador:
    return montar_cena(b.store, padrao=eco).orq


@pytest.fixture
async def api(orq: Orquestrador) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        yield c


async def test_relatorio_bate_com_o_lineage(api: httpx.AsyncClient) -> None:
    r = (await api.get("/api/relatorio", params={"desde": "7d"})).json()
    n = r["numeros"]
    assert n["entregues"] == 2 and n["abertas"] == 3
    assert n["prs"]["mergeados"] == 2 and n["prs"]["fechados"] == 0
    assert n["primeira_revisao"] == {"aprovadas": 1, "com_revisao": 2, "fracao": 0.5}
    assert [s["id"] for s in r["specs"]] == ["SPEC-002", "SPEC-001"]
    for s in r["specs"]:
        lin = (await api.get(f"/api/specs/{s['id']}/lineage")).json()["numeros"]
        assert (s["tarefas"], s["commits"], s["devolucoes"], s["revisoes"]) == (
            lin["tarefas"]["trabalho"],
            lin["commits"]["vigentes"],
            lin["devolucoes"]["total"],
            lin["revisoes"]["total"],
        )
    assert r["semanas"] and sum(x["mergeados"] for x in r["semanas"]) == 2
    assert sum(x["media_s"] for x in r["etapas"]) <= max(s["duracao_s"] for s in r["specs"]) + 1


async def test_periodo_invalido_e_futuro(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/relatorio", params={"desde": "ontem"})).status_code == 422
    r = (await api.get("/api/relatorio", params={"desde": "2020-01-01", "ate": "2020-01-31"})).json()
    assert r["numeros"]["entregues"] == 0 and r["specs"] == []


async def test_downloads_csv_e_markdown(api: httpx.AsyncClient) -> None:
    r = await api.get("/api/relatorio.csv", params={"desde": "7d"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="relatorio.csv"' in r.headers["content-disposition"] and len(r.text.splitlines()) == 3
    r = await api.get("/api/relatorio.md")
    assert r.headers["content-type"].startswith("text/markdown") and "## Specs entregues" in r.text
