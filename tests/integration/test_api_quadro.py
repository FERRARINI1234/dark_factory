"""Quadro de tarefas pela API (`/api/quadro` e o detalhe da tarefa): dados reais da bancada, app em processo."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from typer.testing import CliRunner

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp, criar_app
from dark_factory.cli import app
from dark_factory.domain.models import StatusSpec
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.orchestrator.processos import RegistroServe
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo
from tests.support.bancada import Bancada
from tests.support.orquestracao import MontarCena, eco
from tests.support.servidor import chamar_ferramenta, servidor_no_ar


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


# ---------- CLI e MCP de administração (K5) ----------


def test_cli_quadro_fora_do_ar_le_os_arquivos(b: Bancada) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["quadro", "-f", str(b.store.raiz)])
    assert r.exit_code == 0, r.output
    assert "Em andamento (1)" in r.output and "SPEC-001/T-02 Teste do endpoint · Diego (claude)" in r.output
    assert "gate rodando" not in r.output
    r = runner.invoke(app, ["quadro", "-f", str(b.store.raiz), "--so-andamento"])
    assert "A fazer" not in r.output and "Em andamento (1)" in r.output
    r = runner.invoke(app, ["quadro", "-f", str(b.store.raiz), "--json"])
    assert [c["status"] for c in json.loads(r.output)["colunas"]] == ["todo", "doing", "block", "done"]


async def test_cli_quadro_com_o_serve_no_ar_mostra_o_gate_rodando(b: Bancada, orq: Orquestrador) -> None:
    orq.eventos.publicar("gate_inicio", spec="SPEC-001", tarefa="T-02", rotulo="integracao-T-02")
    async with servidor_no_ar(criar_app(orq)) as url:
        RegistroServe(b.store.runtime).registrar(int(url.rsplit(":", 1)[1]))
        r = await asyncio.to_thread(CliRunner().invoke, app, ["quadro", "-f", str(b.store.raiz)])
    assert r.exit_code == 0, r.output
    assert "gate rodando (integracao-T-02)" in r.output


async def test_mcp_admin_quadro(orq: Orquestrador) -> None:
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_quadro")
        assert not erro and "Quadro · 1 specs abertas · 3 tarefas" in texto and "Feita (1)" in texto
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_quadro", so_andamento=True)
        assert not erro and "Feita" not in texto


async def test_gaveta_abre_tarefa_de_spec_ja_mergeada(b: Bancada, api: httpx.AsyncClient) -> None:
    """O quadro tira a spec fechada, mas um clique antigo no cartão não pode dar 500."""
    s = b.store.obter_spec("SPEC-001")
    b.store.salvar_spec(replace(s, status=StatusSpec.MERGEADA))
    r = await api.get("/api/specs/SPEC-001/tarefas/T-01")
    assert r.status_code == 200 and r.json()["status"] == "done"


async def test_cli_quadro_com_serve_antigo_cai_nos_arquivos(b: Bancada) -> None:
    """Um serve de versão anterior, sem /api/quadro, responde 404: a CLI lê os arquivos em vez de quebrar."""
    vazio = FastAPI()
    async with servidor_no_ar(vazio) as url:
        RegistroServe(b.store.runtime).registrar(int(url.rsplit(":", 1)[1]))
        r = await asyncio.to_thread(CliRunner().invoke, app, ["quadro", "-f", str(b.store.raiz)])
    assert r.exit_code == 0, r.output
    assert "Em andamento (1)" in r.output
