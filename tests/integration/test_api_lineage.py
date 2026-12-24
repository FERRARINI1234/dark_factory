"""Lineage pela API, sobre o fluxo real (bancada): commits ligados à tarefa certa e que sobrevivem ao merge."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp, criar_app
from dark_factory.cli import app
from dark_factory.domain.models import StatusSpec
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo
from tests.support.bancada import Bancada
from tests.support.git import git
from tests.support.orquestracao import MontarCena, eco
from tests.support.servidor import chamar_ferramenta, servidor_no_ar


@pytest.fixture
async def b(bancada: Bancada) -> Bancada:
    """SPEC-001 com três tarefas integradas; o PR abre sozinho depois da última."""
    bancada.fluxo.eventos.ouvir(LinhaDoTempo(bancada.store.runtime).gravar)
    s = bancada.spec("Exportar <img src=x onerror=alert(1)>")
    for titulo, arquivo in (("Serviço", "servico.py"), ("Rota", "rota.py"), ("Docs", "docs.md")):
        await bancada.executar(s, bancada.tarefa(s, titulo), arquivo, "x = 1\ny = 2\n")
    return bancada


@pytest.fixture
def orq(b: Bancada, montar_cena: MontarCena) -> Orquestrador:
    return montar_cena(b.store, padrao=eco).orq


@pytest.fixture
async def api(orq: Orquestrador) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        yield c


def _vigentes(d: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c["tarefa"], c["sha"]) for c in d["commits"] if c["situacao"] == "vigente"]


async def test_tres_tarefas_mergeadas_batem_com_o_git_log_da_main(b: Bancada, api: httpx.AsyncClient) -> None:
    """L1 e L4: antes e depois do merge (worktrees removidos) o lineage mostra os mesmos commits, iguais aos da
    main que levam o trailer da spec."""
    antes = (await api.get("/api/specs/spec-001/lineage")).json()
    assert [t for t, _ in _vigentes(antes)] == ["T-01", "T-02", "T-03"] and not antes["encerrada"]

    await b.f.revisar_pr(b.otto, "SPEC-001", "aprovar", "ok")
    assert b.store.obter_spec("SPEC-001").status is StatusSpec.ARQUIVADA
    depois = (await api.get("/api/specs/SPEC-001/lineage")).json()

    na_main = git(b.remoto, "log", "--reverse", "--format=%H", "--grep", "^Factory-Spec: SPEC-001$", "main").split()
    assert [sha for _, sha in _vigentes(depois)] == na_main
    assert _vigentes(depois) == _vigentes(antes)
    assert depois["encerrada"] and depois["merge_sha"] == na_main[-1]
    assert depois["numeros"]["commits"]["vigentes"] == 3 and depois["numeros"]["commits"]["adicionadas"] == 6
    assert [et["nome"] for et in depois["etapas"]][-1] == "Merge"
    assert all(len(t["marcas"]) >= 4 for t in depois["tarefas"])  # criada, iniciada, tentativa, commit (+ gate)
    historico = (b.store.raiz / "cerebro" / "historico" / "spec-001.md").read_text(encoding="utf-8")
    for tid, sha in zip(["T-01", "T-02", "T-03"], na_main, strict=True):
        assert re.search(rf"^- {tid} .* · commit `{sha[:12]}`$", historico, re.M), historico
    assert f"(merge `{na_main[-1][:12]}`)" in historico
    rastro = depois["rastro"]
    assert rastro["pr"]["status"] == "mergeado" and rastro["merge_sha"] == na_main[-1]
    assert [(t["id"], [c["sha"] for c in t["commits"]]) for t in rastro["tarefas"]] == [
        (tid, [sha]) for tid, sha in zip(["T-01", "T-02", "T-03"], na_main, strict=True)
    ]


async def test_spec_que_nao_existe_da_404(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/specs/SPEC-999/lineage")).status_code == 404


# ---------- CLI e MCP de administração ----------


def test_cli_spec_lineage(b: Bancada) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["spec", "lineage", "spec-001", "-f", str(b.store.raiz)])
    assert r.exit_code == 0, r.output
    assert "Commits: 3 (+6 -0), 0 substituído(s)" in r.output and "T-02 Rota" in r.output
    r = runner.invoke(app, ["spec", "lineage", "SPEC-001", "-f", str(b.store.raiz), "--json"])
    assert json.loads(r.output)["numeros"]["commits"]["vigentes"] == 3
    r = runner.invoke(app, ["spec", "lineage", "SPEC-999", "-f", str(b.store.raiz)])
    assert r.exit_code == 1


async def test_mcp_admin_lineage_spec(orq: Orquestrador) -> None:
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_lineage_spec", spec_id="spec-001")
        assert not erro and "Tarefas: 3 de trabalho" in texto and "Commits:" in texto
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_lineage_spec", spec_id="SPEC-9")
        assert erro
