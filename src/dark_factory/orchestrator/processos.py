"""Processos da fábrica no sistema: o `serve` em execução e as sessões dos provedores que ele abriu."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

from dark_factory.providers.base import VARIAVEL_PERSONA

ARQUIVO_SERVE = "serve.json"
ARQUIVO_PID_SESSAO = "pid"


def vivo(pid: int) -> bool:
    """O processo existe e não terminou (um zumbi, que só espera o pai recolher, conta como terminado)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        estado = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(") ", 1)[1][:1]
    except (OSError, IndexError):
        return True
    return estado != "Z"


@dataclass(frozen=True, slots=True)
class ServeAtivo:
    pid: int
    porta: int


class RegistroServe:
    """`.runtime/serve.json`: impede dois `serve` na mesma fábrica e diz ao `stop` e à CLI onde ele está."""

    def __init__(self, runtime: Path) -> None:
        self.arquivo = runtime / ARQUIVO_SERVE

    def ativo(self) -> ServeAtivo | None:
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
            s = ServeAtivo(int(dados["pid"]), int(dados["porta"]))
        except (OSError, ValueError, KeyError):
            return None
        return s if vivo(s.pid) and _e_um_serve(s.pid) else None

    def registrar(self, porta: int) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(json.dumps({"pid": os.getpid(), "porta": porta}), encoding="utf-8")

    def remover(self) -> None:
        with contextlib.suppress(OSError, ValueError, AttributeError):
            if json.loads(self.arquivo.read_text(encoding="utf-8")).get("pid") == os.getpid():
                self.arquivo.unlink()

    def parar(self, prazo_s: float = 15.0) -> bool:
        """SIGTERM no serve e, passado o prazo, SIGKILL. False quando não havia serve no ar."""
        s = self.ativo()
        if s is None:
            return False
        os.kill(s.pid, signal.SIGTERM)
        limite = time.monotonic() + prazo_s
        while vivo(s.pid) and time.monotonic() < limite:
            time.sleep(0.2)
        if vivo(s.pid):
            with contextlib.suppress(ProcessLookupError):
                os.kill(s.pid, signal.SIGKILL)
        with contextlib.suppress(FileNotFoundError):
            self.arquivo.unlink()
        return True


def _e_um_serve(pid: int) -> bool:
    """Confere pela linha de comando que o pid ainda é um `serve` (o pid de um serve morto pode ter sido
    reaproveitado por outro processo). Sem /proc, confia no pid."""
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return True
    return b"serve" in argv or pid == os.getpid()


def _da_persona(pid: int, persona_uuid: str) -> bool:
    """Confere pelo ambiente que o pid ainda é a sessão da persona (o pid pode ter sido reaproveitado)."""
    try:
        ambiente = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return False
    return f"{VARIAVEL_PERSONA}={persona_uuid}".encode() in ambiente


def encerrar_sessoes_orfas(runtime: Path) -> list[str]:
    """Mata o grupo de processos de sessões que sobreviveram a um serve derrubado (kill -9, queda da máquina)."""
    encerradas: list[str] = []
    for arq in sorted((runtime / "sessoes").glob(f"*/{ARQUIVO_PID_SESSAO}")):
        persona_uuid = arq.parent.name
        try:
            pid = int(arq.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pid = 0
        if pid and vivo(pid) and _da_persona(pid, persona_uuid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
            encerradas.append(persona_uuid)
        arq.unlink(missing_ok=True)
    return encerradas
