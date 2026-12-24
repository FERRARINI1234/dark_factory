"""Quadro de tarefas pela API (`/api/quadro` e o detalhe da tarefa): dados reais da bancada, app em processo."""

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
    """SPEC-001 com T-01 integrada e T-02 em andamento com Diego; a linha do tempo é gravada."""
    bancada.fluxo.eventos.ouvir(LinhaDoTempo(bancada.store.runtime).gravar)
    s = bancada.spec("Exportar <trace>")
    await bancada.executar(s, bancada.tarefa(s, "Endpoint"), "trace.py", "x = 1\n")
    await bancada.iniciar(s, bancada.tarefa(s, "Teste do endpoint"))
    bancada.tarefa(s, "Documentar", responsavel="Otto")
    return bancada


@pytest.fixture
def orq(b: Bancada, montar_cena: MontarCena) -> Orquestrador:
    return montar_cena(b.store, padrao=eco).orq


@pytest.fixture
async def api(orq: Orquestrador) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        yield c


async def test_quadro_mostra_as_tarefas_por_coluna(api: httpx.AsyncClient) -> None:
    q = (await api.get("/api/quadro")).json()
    por_coluna = {c["status"]: [(k["tarefa"], k["titulo"]) for k in c["cartoes"]] for c in q["colunas"]}
    assert por_coluna == {
        "todo": [("T-03", "Documentar")],
        "doing": [("T-02", "Teste do endpoint")],
        "block": [],
        "done": [("T-01", "Endpoint")],
    }
    assert [c["rotulo"] for c in q["colunas"]] == ["A fazer", "Em andamento", "Bloqueada", "Feita"]
    assert [(s["id"], s["titulo"]) for s in q["specs"]] == [("SPEC-001", "Exportar <trace>")]
    assert q["limites"] == {"andamento_s": 7200, "bloqueada_s": 14400}


async def test_cartao_em_andamento_tem_responsavel_e_desde_da_linha_do_tempo(api: httpx.AsyncClient) -> None:
    q = (await api.get("/api/quadro")).json()
    (doing,) = next(c["cartoes"] for c in q["colunas"] if c["status"] == "doing")
    assert doing["responsavel"]["nome"] == "Diego" and doing["desde"] is not None
    assert doing["parada"] is False and doing["gate_rodando"] is None


async def test_gate_em_curso_aparece_e_some_com_os_eventos(api: httpx.AsyncClient, orq: Orquestrador) -> None:
    orq.eventos.publicar("gate_inicio", spec="SPEC-001", tarefa="T-02", rotulo="integracao-T-02")
    q = (await api.get("/api/quadro")).json()
    (doing,) = next(c["cartoes"] for c in q["colunas"] if c["status"] == "doing")
    assert doing["gate_rodando"] == "integracao-T-02"
    orq.eventos.publicar("gate", spec="SPEC-001", tarefa="T-02", rotulo="integracao-T-02", ok=True)
    q = (await api.get("/api/quadro")).json()
    (doing,) = next(c["cartoes"] for c in q["colunas"] if c["status"] == "doing")
    assert doing["gate_rodando"] is None


async def test_gate_inicio_nao_entra_na_linha_do_tempo(api: httpx.AsyncClient, orq: Orquestrador) -> None:
    orq.eventos.publicar("gate_inicio", spec="SPEC-001", tarefa="T-02", rotulo="integracao-T-02")
    linha = (await api.get("/api/specs/SPEC-001/linha-do-tempo")).json()
    assert all(ev["tipo"] != "gate_inicio" for ev in linha)


async def test_detalhe_da_tarefa_traz_corpo_e_historico(api: httpx.AsyncClient) -> None:
    r = await api.get("/api/specs/spec-001/tarefas/t-01")
    assert r.status_code == 200
    d = r.json()
    assert d["tarefa"] == "T-01" and d["status"] == "done" and d["commit"]
    assert "faça" in d["corpo"]
    textos = [e["texto"] for e in d["eventos"]]
    assert any("T-01 criada" in t for t in textos) and any("T-01 integrada" in t for t in textos)
    assert all("T-02" not in t for t in textos)


@pytest.mark.parametrize("caminho", ["/api/specs/SPEC-404/tarefas/T-01", "/api/specs/SPEC-001/tarefas/T-99"])
async def test_detalhe_de_tarefa_inexistente_e_404(api: httpx.AsyncClient, caminho: str) -> None:
    assert (await api.get(caminho)).status_code == 404
