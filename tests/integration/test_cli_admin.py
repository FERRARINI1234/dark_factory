from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import uvicorn
from mcp import Client
from mcp.types import TextContent
from typer.testing import CliRunner

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp
from dark_factory.cli import app
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.store.factory_store import FactoryStore
from tests.integration.test_api import _orq
from tests.integration.test_mcp_fabrica import _porta_livre

runner = CliRunner()


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def _ok(*args: str) -> str:
    r = runner.invoke(app, list(args))
    assert r.exit_code == 0, r.output
    return r.output


def test_cli_do_init_ate_demanda(
    tmp_path: Path, home: Path, repo_remoto: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)  # doctor sem os CLIs da máquina
    _ok("init")
    assert (home / "admin.token").stat().st_mode & 0o777 == 0o600
    pasta = tmp_path / "fab"
    saida = _ok("factory", "new", str(pasta), "--nome", "Alfa", "--repo", str(repo_remoto))
    assert "criada" in saida and (pasta / "repo" / "HEAD").exists()
    assert "Alfa" in _ok("factory", "list")

    personas = _ok("persona", "list")
    assert "Supervisor" in personas and "Revisor" in personas
    _ok(
        "persona",
        "new",
        "Diego",
        "--funcao",
        "Engenheiro de Dados",
        "--agente",
        "supervisor",
        "--chefe",
        "Supervisor",
        "--skill",
        "python",
        "--mcp",
        "context7",
    )
    _ok("persona", "edit", "Diego", "--contexto", "80000")
    store = FactoryStore(pasta.resolve())
    diego = next(p for p in store.listar_personas() if p.nome == "Diego")
    assert diego.janela_contexto_max == 80000 and diego.skills == ("python",)
    _ok("persona", "disable", "Diego")
    assert "INATIVA" in _ok("persona", "list")

    assert "supervisor" in _ok("agente", "list")
    assert "# Supervisor" in _ok("agente", "show", "supervisor")
    assert "registrada" in _ok("demanda", "Exportar trace", "--texto", "em JSON")
    assert store.demandas_pendentes()[0].origem == "cli"

    assert "dark-factory-admin" in _ok("admin-token")
    r = runner.invoke(app, ["doctor"])
    assert "Alfa: ok" in r.output


def test_persona_com_agente_inexistente_falha(tmp_path: Path, repo_remoto: Path) -> None:
    _ok("factory", "new", str(tmp_path / "fab"), "--nome", "Beta", "--repo", str(repo_remoto))
    r = runner.invoke(app, ["persona", "new", "X", "--funcao", "Y", "--agente", "nao-existe"])
    assert r.exit_code == 1


async def _chamar(url: str, ferramenta: str, **args: object) -> tuple[bool, str]:
    async with Client(url) as c:
        r = await c.call_tool(ferramenta, dict(args))
    return r.is_error, "".join(b.text for b in r.content if isinstance(b, TextContent))


async def test_mcp_admin_exige_token_e_gerencia(store_api: FactoryStore) -> None:
    orq = _orq(store_api)
    token = token_admin()
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token))
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=porta, log_level="warning"))
    tarefa = asyncio.create_task(servidor.serve())
    while not servidor.started:
        await asyncio.sleep(0.02)
    base = f"http://127.0.0.1:{porta}/admin"
    try:
        erro, texto = await _chamar(f"{base}/errado", "admin_listar_personas")
        assert erro and "inválido" in texto
        ok = f"{base}/{token}"
        erro, texto = await _chamar(
            ok,
            "admin_criar_persona",
            nome="Lia",
            funcao="QA",
            provedor="claude",
            modelo="claude-haiku-5-5",
            agente_base="python-developer",
            chefe="Sofia",
        )
        assert not erro, texto
        erro, texto = await _chamar(
            ok, "admin_associar_agente", persona="Lia", agente="python-developer", duplicar=True
        )
        assert not erro and "python-developer-lia" in texto
        erro, texto = await _chamar(ok, "registrar_demanda", titulo="Parser", texto="ler YAML")
        assert not erro and "entregue" in texto
        erro, texto = await _chamar(ok, "admin_listar_personas")
        assert "Lia" in texto
    finally:
        servidor.should_exit = True
        await tarefa
