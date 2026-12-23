from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.orchestrator.processos import RegistroServe, encerrar_sessoes_orfas, vivo
from dark_factory.providers.base import VARIAVEL_PERSONA, encerrar_processo, iniciar_processo
from tests.fakes import fabrica_com_equipe
from tests.integration.test_adapters import _spec

PAI_COM_FILHO = "sleep 60 & echo $!; wait"


def _morreu(pid: int, prazo: float = 5.0) -> bool:
    limite = time.monotonic() + prazo
    while time.monotonic() < limite:
        if not vivo(pid):
            return True
        time.sleep(0.05)
    return False


def _sessao_solta(runtime: Path, persona: str, env_persona: str) -> tuple[subprocess.Popen[str], int]:
    """Uma 'sessão' de provedor que sobreviveu ao serve: shell em grupo próprio com um filho."""
    proc = subprocess.Popen(
        ["sh", "-c", PAI_COM_FILHO],
        env={**os.environ, VARIAVEL_PERSONA: env_persona},
        start_new_session=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    filho = int(proc.stdout.readline())
    pasta = runtime / "sessoes" / persona
    pasta.mkdir(parents=True)
    (pasta / "pid").write_text(str(proc.pid))
    return proc, filho


async def test_encerrar_processo_mata_o_grupo_inteiro(tmp_path: Path) -> None:
    proc = await iniciar_processo(
        _spec(tmp_path), "sh", "-c", PAI_COM_FILHO, cwd=tmp_path, stdout=asyncio.subprocess.PIPE
    )
    assert proc.stdout is not None
    filho = int(await proc.stdout.readline())
    assert (tmp_path / "rt" / "pid").read_text() == str(proc.pid)
    await encerrar_processo(proc, espera=2)
    assert _morreu(filho)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="usa /proc")
def test_orfas_da_persona_sao_encerradas_e_alheias_nao(tmp_path: Path) -> None:
    runtime = tmp_path / ".runtime"
    orfa, filho = _sessao_solta(runtime, "u1", "u1")
    alheia, _ = _sessao_solta(runtime, "u2", "outra-coisa")
    try:
        assert encerrar_sessoes_orfas(runtime) == ["u1"]
        orfa.wait(5)
        assert _morreu(filho)
        assert alheia.poll() is None
        assert not list((runtime / "sessoes").glob("*/pid"))
    finally:
        os.killpg(alheia.pid, 9)
        alheia.wait(5)


def test_registro_do_serve(tmp_path: Path) -> None:
    r = RegistroServe(tmp_path)
    assert r.ativo() is None and not r.parar()
    r.registrar(7999)
    ativo = r.ativo()
    assert ativo is not None and ativo.pid == os.getpid() and ativo.porta == 7999
    r.remover()
    assert not (tmp_path / "serve.json").exists()

    morto = subprocess.Popen(["true"])
    morto.wait()
    (tmp_path / "serve.json").write_text(json.dumps({"pid": morto.pid, "porta": 1}))
    assert r.ativo() is None


def test_parar_derruba_o_serve(tmp_path: Path) -> None:
    serve = subprocess.Popen(["sleep", "60"])
    (tmp_path / "serve.json").write_text(json.dumps({"pid": serve.pid, "porta": 7999}))
    assert RegistroServe(tmp_path).parar(prazo_s=2)
    assert serve.wait(5) is not None and not (tmp_path / "serve.json").exists()


def test_cli_serve_recusa_segunda_instancia_e_stop(
    tmp_path: Path, repo_remoto: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    fabrica_registrada = fabrica_com_equipe(tmp_path / "fab", repo_remoto).raiz
    runtime = fabrica_registrada / ".runtime"
    serve = subprocess.Popen(["sleep", "60"])
    runtime.mkdir(exist_ok=True)
    (runtime / "serve.json").write_text(json.dumps({"pid": serve.pid, "porta": 7999}))
    r = CliRunner().invoke(app, ["serve", "-f", str(fabrica_registrada)])
    assert r.exit_code == 1 and "já está no ar" in r.output
    r = CliRunner().invoke(app, ["stop", "-f", str(fabrica_registrada)])
    assert r.exit_code == 0 and "Fábrica parada" in r.output
    serve.wait(5)
    assert "não está no ar" in CliRunner().invoke(app, ["stop", "-f", str(fabrica_registrada)]).output
