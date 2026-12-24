from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from dark_factory.domain.models import Gate
from dark_factory.orchestrator.events import Evento
from dark_factory.providers.isolamento import Nivel, comando_do_gate, fronteira, temporario_de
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


class GatesEmCurso:
    """Gates de tarefa rodando agora, por (spec, tarefa) → rótulo. Ouvinte do EventBus; só existe com o serve no ar.
    Gates sem tarefa (merge, QA) são da spec e ficam de fora."""

    def __init__(self) -> None:
        self._rodando: dict[tuple[str, str], str] = {}

    def ouvir(self, ev: Evento) -> None:
        if ev.tipo not in ("gate_inicio", "gate", "gate_abortado") or not ev.dados.get("tarefa"):
            return
        chave = (str(ev.dados["spec"]).upper(), str(ev.dados["tarefa"]))
        if ev.tipo == "gate_inicio":
            self._rodando[chave] = str(ev.dados.get("rotulo", ""))
        else:
            self._rodando.pop(chave, None)

    def agora(self) -> dict[tuple[str, str], str]:
        return dict(self._rodando)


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
        if self.eventos:
            self.eventos.publicar("gate_inicio", spec=spec_id, tarefa=tarefa, rotulo=rotulo)
        inicio = time.monotonic()
        try:
            r = await self._executar(gate, pasta, spec_id, rotulo)
        except BaseException as exc:
            if self.eventos:  # sem este fim, o quadro mostraria o gate rodando para sempre
                self.eventos.publicar(
                    "gate_abortado",
                    spec=spec_id,
                    tarefa=tarefa,
                    rotulo=rotulo,
                    duracao_s=round(time.monotonic() - inicio, 2),
                    erro=f"{type(exc).__name__}: {exc}",
                )
            raise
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
        ambiente = ambiente_do_gate(os.environ, gate.ambiente)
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
                _matar(proc)
                await proc.wait()
                codigo = None
            except asyncio.CancelledError:  # o serve parando: o gate não pode seguir órfão no worktree
                _matar(proc)
                raise
        return ResultadoGate(codigo == 0, codigo, _cauda(log), log, time.monotonic() - inicio, gate.timeout_s)


def _matar(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


# O gate roda código que as personas escreveram: recebe só o que uma suíte de testes costuma precisar, nunca os
# tokens da fábrica (GH_TOKEN, PAT do Azure, URLs de notificação, chaves de LLM). O mais vai em `gates.ambiente`.
AMBIENTE_DO_GATE = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LANGUAGE",
        "TERM",
        "TZ",
        "TMPDIR",
        "CI",
        "UV_CACHE_DIR",
        "UV_PYTHON",
        "PIP_CACHE_DIR",
        "PYTHONPATH",
        "PYTHONUTF8",
        "NODE_OPTIONS",
        "NVM_DIR",
        "GOPATH",
        "GOROOT",
        "GOCACHE",
        "GOMODCACHE",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "JAVA_HOME",
    }
)
PREFIXOS_DO_GATE = ("LC_", "XDG_")


def ambiente_do_gate(origem: Mapping[str, str], extras: tuple[str, ...] = ()) -> dict[str, str]:
    """As variáveis permitidas de `origem`, mais as `extras` que a fábrica liberou. Sem VIRTUAL_ENV: o venv é o do
    alvo, não o da fábrica."""
    return {k: v for k, v in origem.items() if k in AMBIENTE_DO_GATE or k.startswith(PREFIXOS_DO_GATE) or k in extras}


def isolamento_de(store: FactoryStore) -> Callable[[], tuple[Nivel, tuple[str, ...]]]:
    """Lê o nível de isolamento do FACTORY.md commitado (uma persona não afrouxa o próprio sandbox)."""

    def ler() -> tuple[Nivel, tuple[str, ...]]:
        f = store.carregar_fabrica_commitada()
        return Nivel(f.isolamento), f.sandbox.leitura_negada

    return ler
