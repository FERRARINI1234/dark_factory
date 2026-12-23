"""Panorama da fábrica: `dark-factory status` (sem o serve) e as ferramentas de leitura do MCP de administração."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import uvicorn
from typer.testing import CliRunner

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.admin.panorama import AoVivo, detalhe_spec, panorama
from dark_factory.api.app import com_mcp
from dark_factory.cli import app
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.orchestrator.session_state import EstadoSessoes
from tests.bancada import Bancada
from tests.integration.test_api import _orq
from tests.integration.test_cli_admin import _chamar
from tests.integration.test_mcp_fabrica import _porta_livre


@pytest.fixture
async def b(tmp_path: Path, repo_remoto: Path, monkeypatch: pytest.MonkeyPatch) -> Bancada:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    bancada = await Bancada.montar(tmp_path, repo_remoto)
    s = bancada.spec("Exportar trace")
    await bancada.executar(s, bancada.tarefa(s, "Endpoint"), "trace.py", "x = 1\n")
    t2 = bancada.tarefa(s, "Teste do endpoint")
    await bancada.f.iniciar_tarefa(bancada.diego, s, t2)
    return bancada


def test_panorama_fora_do_ar_mostra_equipe_specs_e_travadas(b: Bancada) -> None:
    EstadoSessoes(b.store.runtime).atualizar(b.otto.uuid, travada=True, motivo="turno sem resposta")
    texto = panorama(b.store)
    assert "fora do ar" in texto
    assert "Diego" in texto and "SPEC-001/T-02 Teste do endpoint" in texto
    assert "TRAVADA: turno sem resposta" in texto
    assert "SPEC-001 Exportar trace · " in texto and "· doing 1 done 1" in texto


def test_panorama_ao_vivo_mostra_pausa_gasto_e_status(b: Bancada) -> None:
    vivo = AoVivo(
        pausada=True, motivo="teto atingido", custo_total_usd=1.5, personas={b.diego.uuid: {"status": "trabalhando"}}
    )
    texto = panorama(b.store, vivo)
    assert "pausada (teto atingido) · gasto US$ 1.50" in texto
    assert "trabalhando · SPEC-001/T-02" in texto


def test_detalhe_da_spec_lista_tarefas_com_responsavel_e_commit(b: Bancada) -> None:
    texto = detalhe_spec(b.store, "SPEC-001")
    assert "T-01 [done] Endpoint · Diego · commit" in texto
    assert "T-02 [doing] Teste do endpoint · Diego" in texto


def test_cli_status_funciona_sem_o_serve(b: Bancada) -> None:
    runner = CliRunner()
    r = runner.invoke(app, ["status", "-f", str(b.store.raiz)])
    assert r.exit_code == 0 and "fora do ar" in r.output and "SPEC-001" in r.output
    r = runner.invoke(app, ["status", "-f", str(b.store.raiz), "--spec", "spec-001"])
    assert r.exit_code == 0 and "T-02 [doing]" in r.output
    r = runner.invoke(app, ["status", "-f", str(b.store.raiz), "--spec", "SPEC-999"])
    assert r.exit_code == 1


async def test_mcp_admin_status_spec_e_mensagem(b: Bancada) -> None:
    orq = _orq(b.store)
    token = token_admin()
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token))
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=porta, log_level="warning"))
    tarefa = asyncio.create_task(servidor.serve())
    while not servidor.started:
        await asyncio.sleep(0.02)
    url = f"http://127.0.0.1:{porta}/admin/{token}"
    try:
        erro, texto = await _chamar(url, "admin_status")
        assert not erro and "rodando" in texto and "SPEC-001" in texto
        erro, texto = await _chamar(url, "admin_ver_spec", spec_id="spec-001")
        assert not erro and "T-02 [doing]" in texto
        erro, texto = await _chamar(url, "admin_ver_spec", spec_id="SPEC-404")
        assert erro and "não existe" in texto
        erro, texto = await _chamar(url, "admin_falar_com_persona", persona="diego", texto="priorize o teste")
        assert not erro and "entregue a Diego" in texto
        assert any("priorize o teste" in m.texto for m in orq.mailbox.historico(b.diego.uuid))
    finally:
        servidor.should_exit = True
        await tarefa
