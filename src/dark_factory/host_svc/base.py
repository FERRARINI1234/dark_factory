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
    issue: str | None = None
    """Issue (GitHub) ou work item (Azure DevOps) que o PR fecha."""


@dataclass(frozen=True, slots=True)
class Issue:
    numero: str
    titulo: str
    corpo: str
    url: str


PADROES_DE_ISSUE = (
    re.compile(r"github\.com/[^/\s]+/[^/\s]+/issues/(\d+)"),
    re.compile(r"/_workitems/edit/(\d+)"),
    re.compile(r"\bAB#(\d+)\b"),
    re.compile(r"(?<![\w/&])#(\d+)\b"),
)


class IssueInvalida(ValueError):
    pass


def numero_de_issue(valor: str | None) -> str | None:
    """'#12', '12' ou vazio; qualquer outra coisa é recusada (o número vai para o corpo do PR e para o gh/az)."""
    numero = (valor or "").strip().lstrip("#")
    if not numero:
        return None
    if not re.fullmatch(r"\d{1,9}", numero):
        raise IssueInvalida(f"issue '{valor}' inválida: passe só o número, como 12 ou #12")
    return numero


def issue_citada(texto: str) -> str | None:
    """Número da primeira issue citada no texto: URL de issue do GitHub, de work item do Azure DevOps, AB#N ou #N."""
    for padrao in PADROES_DE_ISSUE:
        if achado := padrao.search(texto):
            return achado.group(1)
    return None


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

    async def ler_issue(self, numero: str) -> Issue: ...
    async def comentar_issue(self, numero: str, texto: str) -> None: ...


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


def url_do_commit(url_do_pr: str | None, sha: str) -> str | None:
    """O commit no host, derivado da URL do PR: GitHub (`…/pull/N`) e Azure DevOps (`…/_git/repo/pullrequest/N`).
    Host local, ou URL que não reconheço: None."""
    achado = re.match(r"(https?://.+?)/(?:pull|pullrequest)/\d+/?$", url_do_pr or "")
    return f"{achado.group(1)}/commit/{sha}" if achado else None
