"""Processos de verdade: grupo de processos da sessão, sessões órfãs e o registro do `serve` (serve.json)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.orchestrator.processos import RegistroServe, encerrar_sessoes_orfas, vivo
from dark_factory.providers.base import (
    VARIAVEL_PERSONA,
    encerrar_processo,
    identidade_do_processo,
    iniciar_processo,
)
from dark_factory.store.factory_store import FactoryStore
from tests.support.sessao import sessao_spec

pytestmark = pytest.mark.posix

PAI_COM_FILHO = "sleep 60 & echo $!; wait"


def _morreu(pid: int, prazo: float = 5.0) -> bool:
    limite = time.monotonic() + prazo
    while time.monotonic() < limite:
        if not vivo(pid):
            return True
        time.sleep(0.05)
    return False


class Processos:
    """Processos de verdade criados pelo teste, cada um no próprio grupo; todos morrem no teardown."""

    def __init__(self) -> None:
        self._criados: list[subprocess.Popen[str]] = []
        self._grupos: list[int] = []

    def iniciar(self, *comando: str, **opcoes: Any) -> subprocess.Popen[str]:
        proc = subprocess.Popen(list(comando), start_new_session=True, text=True, **opcoes)
        self._criados.append(proc)
        return proc

    def matar_no_fim(self, grupo: int) -> None:
        """Para processos que o teste não criou com `iniciar` (por exemplo, via `iniciar_processo`)."""
        self._grupos.append(grupo)

    def encerrar(self) -> None:
        for grupo in [*self._grupos, *(p.pid for p in self._criados)]:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(grupo, signal.SIGKILL)
        for proc in self._criados:
            proc.wait(5)

    def serve_de_mentira(self) -> subprocess.Popen[str]:
        """Um processo vivo qualquer para fazer o papel do `serve` registrado em serve.json."""
        # "serve" na linha de comando: o registro confere que o pid ainda é um serve
        return self.iniciar(sys.executable, "-c", "import time; time.sleep(60)", "dark-factory", "serve")

    def sessao_solta(self, runtime: Path, persona: str, env_persona: str) -> tuple[subprocess.Popen[str], int]:
        """Uma "sessão" de provedor que sobreviveu ao serve: shell em grupo próprio com um filho.

        Grava em `.runtime/sessoes/<persona>/pid` a identidade do processo (pid e instante de criação, como
        `iniciar_processo` faz) e devolve `(shell, pid_do_filho)`.
        """
        proc = self.iniciar(
            "sh", "-c", PAI_COM_FILHO, env={**os.environ, VARIAVEL_PERSONA: env_persona}, stdout=subprocess.PIPE
        )
        assert proc.stdout is not None
        filho = int(proc.stdout.readline())
        pasta = runtime / "sessoes" / persona
        pasta.mkdir(parents=True)
        (pasta / "pid").write_text(identidade_do_processo(proc.pid))
        return proc, filho


@pytest.fixture
def processos() -> Iterator[Processos]:
    p = Processos()
    yield p
    p.encerrar()


async def test_encerrar_processo_mata_o_grupo_inteiro_inclusive_os_filhos(tmp_path: Path, processos: Processos) -> None:
    proc = await iniciar_processo(
        sessao_spec(tmp_path), "sh", "-c", PAI_COM_FILHO, cwd=tmp_path, stdout=asyncio.subprocess.PIPE
    )
    processos.matar_no_fim(proc.pid)
    assert proc.stdout is not None
    filho = int(await proc.stdout.readline())
    assert (tmp_path / "rt" / "pid").read_text().split()[0] == str(proc.pid)
    await encerrar_processo(proc, espera=2)
    assert _morreu(filho)


def test_sessoes_orfas_da_persona_sao_encerradas_e_processos_alheios_nao(tmp_path: Path, processos: Processos) -> None:
    """As "alheias" têm pid registrado, mas o pid foi reaproveitado: uma nasceu em outro instante, a outra não
    tem a marca da persona no ambiente (essa prova só vale onde o sistema mostra o ambiente)."""
    runtime = tmp_path / ".runtime"
    orfa, filho = processos.sessao_solta(runtime, "u1", "u1")
    outra_hora, _ = processos.sessao_solta(runtime, "u2", "u2")
    (runtime / "sessoes" / "u2" / "pid").write_text(f"{outra_hora.pid} 12.0")
    sem_marca, _ = processos.sessao_solta(runtime, "u3", "outra-coisa")
    encerradas = encerrar_sessoes_orfas(runtime)
    assert "u1" in encerradas and "u2" not in encerradas
    orfa.wait(5)
    assert _morreu(filho)
    assert outra_hora.poll() is None
    if sys.platform.startswith("linux"):
        assert "u3" not in encerradas and sem_marca.poll() is None
    assert not list((runtime / "sessoes").glob("*/pid"))


def test_pid_no_formato_antigo_so_com_o_numero_ainda_e_reconhecido(tmp_path: Path, processos: Processos) -> None:
    runtime = tmp_path / ".runtime"
    orfa, filho = processos.sessao_solta(runtime, "u1", "u1")
    (runtime / "sessoes" / "u1" / "pid").write_text(str(orfa.pid))
    if sys.platform.startswith("linux"):
        assert encerrar_sessoes_orfas(runtime) == ["u1"]
        assert _morreu(filho)


def test_processo_claude_sem_a_marca_da_fabrica_sobrevive_a_limpeza_e_ao_stop(
    fabrica: FactoryStore, processos: Processos, tmp_path: Path
) -> None:
    """Princípio P1: uma sessão do Claude Code aberta fora da fábrica nunca é encerrada por ela."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").symlink_to(Path(sys.executable))
    de_fora = processos.iniciar(str(bin_dir / "claude"), "-c", "import time; time.sleep(60)")
    encerrar_sessoes_orfas(fabrica.runtime)
    CliRunner().invoke(app, ["stop", "-f", str(fabrica.raiz)])
    time.sleep(0.2)
    assert de_fora.poll() is None and vivo(de_fora.pid)


def test_sem_serve_json_nao_ha_serve_ativo_e_parar_nao_faz_nada(tmp_path: Path) -> None:
    r = RegistroServe(tmp_path)
    assert r.ativo() is None and not r.parar()


def test_serve_registrado_fica_ativo_com_pid_e_porta(tmp_path: Path) -> None:
    r = RegistroServe(tmp_path)
    r.registrar(7999)
    ativo = r.ativo()
    assert ativo is not None and ativo.pid == os.getpid() and ativo.porta == 7999


def test_remover_apaga_o_registro_do_proprio_processo(tmp_path: Path) -> None:
    r = RegistroServe(tmp_path)
    r.registrar(7999)
    r.remover()
    assert not (tmp_path / "serve.json").exists()


def test_serve_json_de_processo_morto_nao_conta_como_ativo(tmp_path: Path) -> None:
    morto = subprocess.Popen(["true"])
    morto.wait()
    (tmp_path / "serve.json").write_text(json.dumps({"pid": morto.pid, "porta": 1}))
    assert RegistroServe(tmp_path).ativo() is None


def test_parar_derruba_o_serve_e_apaga_o_registro(tmp_path: Path, processos: Processos) -> None:
    serve = processos.serve_de_mentira()
    (tmp_path / "serve.json").write_text(json.dumps({"pid": serve.pid, "porta": 7999}))
    assert RegistroServe(tmp_path).parar(prazo_s=2)
    assert serve.wait(5) is not None and not (tmp_path / "serve.json").exists()


@pytest.fixture
def serve_no_ar(fabrica: FactoryStore, processos: Processos) -> subprocess.Popen[str]:
    """Um processo vivo registrado como o `serve` da `fabrica`."""
    serve = processos.serve_de_mentira()
    fabrica.runtime.mkdir(exist_ok=True)
    (fabrica.runtime / "serve.json").write_text(json.dumps({"pid": serve.pid, "porta": 7999}))
    return serve


def test_cli_serve_recusa_subir_segunda_instancia(fabrica: FactoryStore, serve_no_ar: subprocess.Popen[str]) -> None:
    r = CliRunner().invoke(app, ["serve", "-f", str(fabrica.raiz)])
    assert r.exit_code == 1 and "já está no ar" in r.output


def test_cli_stop_derruba_o_serve_no_ar(fabrica: FactoryStore, serve_no_ar: subprocess.Popen[str]) -> None:
    r = CliRunner().invoke(app, ["stop", "-f", str(fabrica.raiz)])
    assert r.exit_code == 0 and "Fábrica parada" in r.output
    assert serve_no_ar.wait(5) is not None


def test_cli_stop_sem_serve_avisa_que_nao_esta_no_ar(fabrica: FactoryStore) -> None:
    assert "não está no ar" in CliRunner().invoke(app, ["stop", "-f", str(fabrica.raiz)]).output


def test_serve_json_com_pid_reaproveitado_por_outro_processo_nao_conta(tmp_path: Path, processos: Processos) -> None:
    """O serve morreu com kill -9 e o pid passou a outro programa: stop não pode matar esse programa."""
    alheio = processos.iniciar("sleep", "60")
    (tmp_path / "serve.json").write_text(json.dumps({"pid": alheio.pid, "porta": 7999}))
    assert RegistroServe(tmp_path).ativo() is None
    assert not RegistroServe(tmp_path).parar(prazo_s=1)
    assert alheio.poll() is None


def test_remover_tolera_serve_json_corrompido(tmp_path: Path) -> None:
    (tmp_path / "serve.json").write_text("{quebrado")
    RegistroServe(tmp_path).remover()
