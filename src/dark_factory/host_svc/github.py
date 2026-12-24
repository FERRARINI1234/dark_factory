from __future__ import annotations

import json
import re
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.host_svc.base import HostErro, Issue, PedidoPR, numero_do_pr, rodar


def repo_github(url: str) -> str:
    achado = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    if not achado:
        raise HostErro(f"URL do GitHub não reconhecida: {url}")
    return achado.group(1)


class GitHubHost:
    """PRs via `gh`. A revisão vira comentário: o GitHub não deixa a mesma conta aprovar o próprio PR."""

    nome = "github"

    def __init__(self, url_repo: str, cwd: Path) -> None:
        self.repo = repo_github(url_repo)
        self.cwd = cwd

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest:
        codigo, out, err = await rodar(
            self.cwd,
            "gh",
            "pr",
            "create",
            "--repo",
            self.repo,
            "--head",
            pedido.branch,
            "--base",
            pedido.base,
            "--title",
            pedido.titulo,
            "--body",
            f"{pedido.corpo}\n\nCloses #{pedido.issue}" if pedido.issue else pedido.corpo,
        )
        if codigo != 0:
            raise HostErro(f"gh pr create: {err or out}")
        return PullRequest(url=out.splitlines()[-1], status="aberto")

    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None:
        veredito = "Aprovado pelo revisor da fábrica" if aprovado else "Mudanças pedidas pelo revisor da fábrica"
        codigo, out, err = await rodar(
            self.cwd,
            "gh",
            "pr",
            "comment",
            numero_do_pr(pr.url),
            "--repo",
            self.repo,
            "--body",
            f"**{veredito}**\n\n{comentarios}",
        )
        if codigo != 0:
            raise HostErro(f"gh pr comment: {err or out}")

    async def ler_issue(self, numero: str) -> Issue:
        codigo, out, err = await rodar(
            self.cwd, "gh", "issue", "view", numero, "--repo", self.repo, "--json", "title,body,url"
        )
        if codigo != 0:
            raise HostErro(f"gh issue view: {err or out}")
        dados = json.loads(out)
        return Issue(numero, dados.get("title", ""), dados.get("body") or "", dados.get("url", ""))

    async def comentar_issue(self, numero: str, texto: str) -> None:
        codigo, out, err = await rodar(self.cwd, "gh", "issue", "comment", numero, "--repo", self.repo, "--body", texto)
        if codigo != 0:
            raise HostErro(f"gh issue comment: {err or out}")

    async def estado(self, pr: PullRequest) -> str:
        codigo, out, err = await rodar(
            self.cwd, "gh", "pr", "view", numero_do_pr(pr.url), "--repo", self.repo, "--json", "state", "-q", ".state"
        )
        if codigo != 0:
            raise HostErro(f"gh pr view: {err or out}")
        return {"MERGED": "mergeado", "CLOSED": "fechado"}.get(out.strip(), "aberto")

    async def merge(self, pr: PullRequest) -> bool:
        codigo, _, _ = await rodar(self.cwd, "gh", "pr", "merge", numero_do_pr(pr.url), "--repo", self.repo, "--merge")
        return codigo == 0
