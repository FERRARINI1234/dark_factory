from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.providers.base import VARIAVEL_PERSONA
from dark_factory.store.factory_store import FactoryStore

runner = CliRunner()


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


@pytest.mark.parametrize("comando", [["serve"], ["init"], ["factory", "new", "x", "--nome", "a", "--repo", "b"]])
def test_cli_recusa_dentro_da_persona(comando: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    r = CliRunner().invoke(app, comando)
    assert r.exit_code == 2 and "dentro da sessão de uma persona" in r.output


def test_cli_lista_fabricas_dentro_da_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    assert CliRunner().invoke(app, ["factory", "list"]).exit_code == 0


def test_at11_doctor_avisa_sem_gate_e_factory_md_alterado(
    tmp_path: Path, repo_remoto: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)  # não roda os CLIs da máquina
    runner = CliRunner()
    pasta = tmp_path / "fab"
    assert (
        runner.invoke(app, ["factory", "new", str(pasta), "--nome", "Alfa", "--repo", str(repo_remoto)]).exit_code == 0
    )
    saida = runner.invoke(app, ["doctor"]).output
    assert "Alfa: sem gate" in saida and "não commitada" not in saida

    with (pasta / "FACTORY.md").open("a") as f:
        f.write("\nmudança à mão\n")
    assert "Alfa: FACTORY.md tem mudança não commitada" in runner.invoke(app, ["doctor"]).output

    pasta2 = tmp_path / "fab2"
    r = runner.invoke(
        app, ["factory", "new", str(pasta2), "--nome", "Beta", "--repo", str(repo_remoto), "--gate", "uv run pytest -q"]
    )
    assert r.exit_code == 0
    assert "Beta: sem gate" not in runner.invoke(app, ["doctor"]).output
