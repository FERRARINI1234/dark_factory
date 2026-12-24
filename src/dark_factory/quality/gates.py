from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from dark_factory.domain.models import Gate
from dark_factory.isolamento import Nivel, comando_do_gate, fronteira, temporario_de
from dark_factory.store.factory_store import FactoryStore


class Publicador(Protocol):
    def publicar(self, tipo: str, **dados: Any) -> None: ...


LINHAS_FINAIS = 60
LIMITE_FINAL = 4000


@dataclass(frozen=True, slots=True)
class ResultadoGate:
    ok: bool
    codigo: int | None  # None = estourou o tempo
    final: str  # últimas linhas da saída, para a mensagem ao agente
    log: Path
    duracao_s: float
    timeout_s: int

    def resumo(self) -> str:
        motivo = f"estourou {self.timeout_s} s" if self.codigo is None else f"terminou com código {self.codigo}"
        return f"O gate {motivo}. Log completo: {self.log}\n\n```\n{self.final}\n```"


def _cauda(arquivo: Path) -> str:
    texto = arquivo.read_text(encoding="utf-8", errors="replace")
    final = "\n".join(texto.splitlines()[-LINHAS_FINAIS:])
    return final[-LIMITE_FINAL:]


class Gates:
    """Roda o comando de gate num worktree, com tempo máximo, e grava o log em .runtime/gates/<spec>/."""

    def __init__(
        self,
        runtime: Path,
        eventos: Publicador | None = None,
        isolamento: Callable[[], tuple[Nivel, tuple[str, ...]]] = lambda: (Nivel.NENHUM, ()),
    ) -> None:
        self.runtime = runtime
        self.eventos = eventos
        self.isolamento = isolamento
        """Nível da fábrica e caminhos extras negados, lidos a cada gate (o FACTORY.md commitado)."""

    async def rodar(
        self, gate: Gate, pasta: Path, spec_id: str, rotulo: str, tarefa: str | None = None
    ) -> ResultadoGate:
        r = await self._executar(gate, pasta, spec_id, rotulo)
        if self.eventos:
            self.eventos.publicar(
                "gate",
                spec=spec_id,
                tarefa=tarefa,
                rotulo=rotulo,
                ok=r.ok,
                codigo=r.codigo,
                duracao_s=round(r.duracao_s, 2),
                log=str(r.log),
            )
        return r

    async def _executar(self, gate: Gate, pasta: Path, spec_id: str, rotulo: str) -> ResultadoGate:
        log = self.runtime / "gates" / spec_id.lower() / f"{rotulo}-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        inicio = time.monotonic()
        nivel, extras = self.isolamento()
        temporario = temporario_de(f"gate-{spec_id.lower()}")
        limites = fronteira(nivel, self.runtime.parent, pasta, temporario, extras)
        ambiente = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # o venv é o do alvo, não o da fábrica
        with log.open("wb") as saida:
            proc = await asyncio.create_subprocess_exec(
                *comando_do_gate(limites, gate.comando),
                cwd=pasta,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=saida,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
                env={**ambiente, "TMPDIR": str(temporario)} if limites.ativa else ambiente,
            )
            codigo: int | None
            try:
                codigo = await asyncio.wait_for(proc.wait(), gate.timeout_s)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                codigo = None
        return ResultadoGate(codigo == 0, codigo, _cauda(log), log, time.monotonic() - inicio, gate.timeout_s)


def isolamento_de(store: FactoryStore) -> Callable[[], tuple[Nivel, tuple[str, ...]]]:
    """Lê o nível de isolamento do FACTORY.md commitado (uma persona não afrouxa o próprio sandbox)."""

    def ler() -> tuple[Nivel, tuple[str, ...]]:
        f = store.carregar_fabrica_commitada()
        return Nivel(f.isolamento), f.sandbox.leitura_negada

    return ler
