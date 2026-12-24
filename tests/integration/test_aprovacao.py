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
from dark_factory.domain.states import TransicaoInvalida
from dark_factory.host_svc.base import HostErro
from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.spec_flow import DecisaoInvalida
from dark_factory.store.factory_store import FactoryStore
from tests.support.bancada import Bancada
from tests.support.dubles import HostFalso
from tests.support.orquestracao import MontarCena, eco


def _modo(b: Bancada, modo: str) -> None:
    b.store.salvar_fabrica(replace(b.store.carregar_fabrica(), aprovacao=modo))
    b.store.commit(f"aprovação {modo}")


async def _ate_aprovada_pelo_revisor(b: Bancada, titulo: str) -> str:
    s = b.spec(titulo)
    await b.executar(s, b.tarefa(s, "A"), "a.py", "a = 1\n")
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    return s


async def test_modo_dono_segura_o_merge_depois_do_revisor(bancada: Bancada) -> None:
    _modo(bancada, "dono")
    s = await _ate_aprovada_pelo_revisor(bancada, "Relatório")
    assert bancada.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO
    assert "T-01: A" not in bancada.log_remoto()


async def test_dono_nao_reprova_sem_motivo(bancada: Bancada) -> None:
    _modo(bancada, "dono")
    s = await _ate_aprovada_pelo_revisor(bancada, "Relatório")
    with pytest.raises(DecisaoInvalida, match="ao menos um motivo"):
        await bancada.fluxo.apos_decisao_do_dono(s, False, [" "])


async def test_reprovacao_do_dono_vira_tarefa_e_reabre_a_spec(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "dono")
    s = await _ate_aprovada_pelo_revisor(b, "Relatório")
    criadas = await b.fluxo.apos_decisao_do_dono(s, False, ["falta o total no rodapé"])
    t = b.store.obter_tarefa(s, criadas[0])
    assert t.titulo == "Dono: falta o total no rodapé" and t.status is StatusTarefa.TODO and t.criada_por == "dono"
    assert b.store.obter_spec(s).status is StatusSpec.EM_ANDAMENTO


async def test_correcao_volta_ao_dono_e_a_aprovacao_faz_o_merge(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "dono")
    s = await _ate_aprovada_pelo_revisor(b, "Relatório")
    (tid,) = await b.fluxo.apos_decisao_do_dono(s, False, ["falta o total no rodapé"])
    b.f.delegar_tarefa(b.sofia, "Diego", "corrija", s, tid)
    await b.executar(s, tid, "rodape.py", "total = 1\n")
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO

    await b.fluxo.apos_decisao_do_dono(s, True, [])
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert b.log_remoto()[:2] == [f"{tid}: Dono: falta o total no rodapé", "T-01: A"]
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


async def test_merge_automatico_que_falha_por_erro_do_host_e_refeito_pelo_watchdog(bancada: Bancada) -> None:
    b = bancada
    host = HostFalso(real=b.fluxo.host, erros_de_merge=[HostErro("503 do host")])
    b.fluxo.host = host
    s = await _ate_aprovada_pelo_revisor(b, "Instável")
    assert b.store.obter_spec(s).status is StatusSpec.APROVADA
    assert "503 do host" in b.correio.mensagens[-1].texto

    await b.fluxo.verificar_host()

    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA and "T-01: A" in b.log_remoto()


async def test_merge_segurado_por_politica_conclui_quando_o_host_mergeia(bancada: Bancada) -> None:
    b = bancada
    host = HostFalso(real=b.fluxo.host, merge_bloqueado=True)
    b.fluxo.host = host
    s = await _ate_aprovada_pelo_revisor(b, "Com política")
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_POLITICA

    await b.fluxo.verificar_host()
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_POLITICA
    host.estado_fixo = "mergeado"
    await b.fluxo.verificar_host()

    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA


async def test_modo_host_com_erro_do_host_avisa_o_supervisor_e_continua_aguardando(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "host")
    s = await _ate_aprovada_pelo_revisor(b, "Host fora")
    b.fluxo.host = HostFalso(real=b.fluxo.host, erro_estado=HostErro("503"))

    await b.fluxo.verificar_host()

    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO
    assert "Não consegui consultar o PR" in b.correio.mensagens[-1].texto


async def test_revisao_repetida_do_pr_e_recusada_sem_novo_voto(bancada: Bancada) -> None:
    b = bancada
    _modo(b, "dono")
    s = await _ate_aprovada_pelo_revisor(b, "Repetida")
    with pytest.raises(Recusa, match="não está em revisão"):
        await b.f.revisar_pr(b.otto, s, "aprovar", "de novo")
    with pytest.raises(TransicaoInvalida, match="já não está em em_revisao"):
        await b.fluxo.apos_revisao_de_pr(s, True, "concorrente")
    assert b.store.obter_spec(s).status is StatusSpec.AGUARDANDO_DONO


async def test_dono_reprova_pela_api_e_cada_motivo_vira_tarefa(montar_cena: MontarCena, bancada: Bancada) -> None:
    b = bancada
    _modo(b, "dono")
    s = await _ate_aprovada_pelo_revisor(b, "Pela API")
    orq = montar_cena(b.store, padrao=eco).orq
    orq.fluxo = b.fluxo
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        r = await c.post(f"/api/specs/{s}/aprovacao", json={"aprovar": False, "motivos": ["faltou o filtro"]})
    assert r.status_code == 200 and r.json()["status"] == "em_andamento"
    assert b.store.obter_tarefa(s, r.json()["tarefas"][0]).titulo == "Dono: faltou o filtro"


def test_o_lock_da_spec_nao_depende_da_caixa_do_id(bancada: Bancada) -> None:
    assert bancada.fluxo._lock("spec-001") is bancada.fluxo._lock("SPEC-001")
