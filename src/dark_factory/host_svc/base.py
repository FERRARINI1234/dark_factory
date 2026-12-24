from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from dark_factory.domain.models import PullRequest


class HostErro(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PedidoPR:
    branch: str
    base: str
    titulo: str
    corpo: str


class HostPR(Protocol):
    """Onde vive o repositório alvo: abrir PR, registrar a revisão do agente e fazer o merge."""

    nome: str

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest: ...
    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None: ...
    async def merge(self, pr: PullRequest) -> bool:
        """True se mergeou; False se uma política do host impediu (aguardando_politica)."""
        ...

    async def estado(self, pr: PullRequest) -> str:
        """'aberto', 'mergeado' ou 'fechado' (sem merge): usado no modo de aprovação `host`."""
        ...


async def rodar(cwd: Path, *args: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    return proc.returncode or 0, out.decode().strip(), err.decode().strip()


def numero_do_pr(url: str | None) -> str:
    achado = re.search(r"/(\d+)/?$", url or "")
    if not achado:
        raise HostErro(f"não reconheço o número do PR em {url!r}")
    return achado.group(1)
