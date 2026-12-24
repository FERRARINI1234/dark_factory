"""Modos de aprovação: `dono` espera a decisão do dono; `host` espera o merge (ou o fechamento) no host."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.api.app import criar_app
from dark_factory.cli import app
from dark_factory.domain.models import StatusSpec, StatusTarefa
from dark_factory.orchestrator.spec_flow import DecisaoInvalida
from dark_factory.store.factory_store import FactoryStore
from tests.support.bancada import Bancada
from tests.support.orquestracao import MontarCena, eco


def _modo(b: Bancada, modo: str) -> None:
    b.store.salvar_fabrica(replace(b.store.carregar_fabrica(), aprovacao=modo))
    b.store.commit(f"aprovação {modo}")


async def _ate_aprovada_pelo_revisor(b: Bancada, titulo: str) -> str:
    s = b.spec(titulo)
    await b.executar(s, b.tarefa(s, "A"), "a.py", "a = 1\n")
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    return s


async def test_modo_dono_reprova_com_tarefas_e_depois_aprova_o_merge(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "dono")
    s = await _ate_aprovada_pelo_revisor(b, "Relatório")
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO
    assert "T-01: A" not in b.log_remoto()
    with pytest.raises(DecisaoInvalida, match="ao menos um motivo"):
        await b.fluxo.apos_decisao_do_dono(s, False, [" "])

    criadas = await b.fluxo.apos_decisao_do_dono(s, False, ["falta o total no rodapé"])

    t = b.store.obter_tarefa(s, criadas[0])
    assert t.titulo == "Dono: falta o total no rodapé" and t.status is StatusTarefa.TODO and t.criada_por == "dono"
    assert b.store.obter_spec(s).status is StatusSpec.EM_ANDAMENTO
    b.f.delegar_tarefa(b.sofia, "Diego", "corrija", s, t.id)
    await b.executar(s, t.id, "rodape.py", "total = 1\n")
    assert b.store.obter_spec(s).status is StatusSpec.EM_REVISAO
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO

    await b.fluxo.apos_decisao_do_dono(s, True, [])
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert b.log_remoto()[:2] == [f"{t.id}: Dono: falta o total no rodapé", "T-01: A"]
    with pytest.raises(DecisaoInvalida, match="não aguarda o dono"):
        await b.fluxo.apos_decisao_do_dono(s, True, [])


async def test_modo_host_segue_quando_o_dono_mergeia_no_host(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "host")
    s = await _ate_aprovada_pelo_revisor(b, "Exportar")
    await b.fluxo.verificar_host()
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO
    with pytest.raises(DecisaoInvalida, match="modo de aprovação 'dono'"):
        await b.fluxo.apos_decisao_do_dono(s, True, [])

    pr = json.loads((b.store.runtime / "prs" / "1.json").read_text())
    subprocess.run(
        ["git", "-C", str(b.remoto), "update-ref", "refs/heads/main", f"refs/heads/{pr['branch']}"], check=True
    )
    await b.fluxo.verificar_host()

    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.ARQUIVADA and spec.pr.status == "mergeado"
    assert not list((b.store.raiz / "worktrees").glob(f"*/{s.lower()}"))
    assert (b.store.raiz / "cerebro" / "historico" / f"{s.lower()}.md").exists()


async def test_modo_host_arquiva_quando_o_dono_fecha_o_pr(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "host")
    s = await _ate_aprovada_pelo_revisor(b, "Descartada")
    arquivo = b.store.runtime / "prs" / "1.json"
    arquivo.write_text(json.dumps({**json.loads(arquivo.read_text()), "fechado": True}))
    await b.fluxo.verificar_host()
    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.ARQUIVADA and spec.pr.status == "fechado"
    assert "T-01: A" not in b.log_remoto()


async def test_decisao_pela_api_e_cli_sem_fabrica_no_ar(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    orq = montar_cena(fabrica_clonada, padrao=eco).orq
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        assert (await c.post("/api/specs/SPEC-404/aprovacao", json={"aprovar": True})).status_code == 404
        assert (await c.get("/api/fabrica")).json()["aprovacao"] == "automatica"
    r = CliRunner().invoke(app, ["aprovar", "SPEC-001", "-f", str(fabrica_clonada.raiz)])
    assert r.exit_code == 1 and "precisa estar no ar" in r.output


async def test_mcp_admin_recusa_decisao_fora_do_modo_dono(bancada: Bancada, montar_cena: MontarCena) -> None:
    from dark_factory.admin.fabricas import token_admin
    from dark_factory.admin.mcp_admin import criar_mcp_admin
    from dark_factory.api.app import com_mcp
    from dark_factory.mcp_server.server import criar_servidor_mcp
    from tests.support.orquestracao import fluxo_real
    from tests.support.servidor import chamar_ferramenta, servidor_no_ar

    s = bancada.spec("X")
    orq = montar_cena(bancada.store, padrao=eco, fluxo=fluxo_real).orq
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        url = f"{raiz}/admin/{token_admin()}"
        erro, texto = await chamar_ferramenta(url, "admin_aprovar_spec", spec_id=s, decisao="aprovar")
        assert erro and "modo de aprovação 'dono'" in texto
        erro, texto = await chamar_ferramenta(url, "admin_aprovar_spec", spec_id=s, decisao="talvez")
        assert erro and "'aprovar' ou 'reprovar'" in texto
