from __future__ import annotations

import json
import re
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.host_svc.base import HostErro, Issue, PedidoPR, numero_do_pr, rodar


def partes_azure(url: str) -> tuple[str, str, str]:
    """(organização, projeto, repositório) de uma URL https://dev.azure.com/org/proj/_git/repo."""
    achado = re.search(r"dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/?#]+)", url) or re.search(
        r"([^/.]+)\.visualstudio\.com/([^/]+)/_git/([^/?#]+)", url
    )
    if not achado:
        raise HostErro(f"URL do Azure DevOps não reconhecida: {url}")
    org, projeto, repo = achado.groups()
    return org, projeto, repo.removesuffix(".git")


class AzureDevOpsHost:
    """PRs via `az repos` (extensão azure-devops)."""

    nome = "azure_devops"

    def __init__(self, url_repo: str, cwd: Path) -> None:
        self.org, self.projeto, self.repo = partes_azure(url_repo)
        self.cwd = cwd

    def _comuns(self) -> list[str]:
        return ["--org", f"https://dev.azure.com/{self.org}", "--output", "json"]

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest:
        codigo, out, err = await rodar(
            self.cwd,
            "az",
            "repos",
            "pr",
            "create",
            "--project",
            self.projeto,
            "--repository",
            self.repo,
            "--source-branch",
            pedido.branch,
            "--target-branch",
            pedido.base,
            "--title",
            pedido.titulo,
            "--description",
            pedido.corpo,
            *(["--work-items", pedido.issue] if pedido.issue else []),
            *self._comuns(),
        )
        if codigo != 0:
            raise HostErro(f"az repos pr create: {err or out}")
        pr_id = json.loads(out)["pullRequestId"]
        url = f"https://dev.azure.com/{self.org}/{self.projeto}/_git/{self.repo}/pullrequest/{pr_id}"
        return PullRequest(url=url, status="aberto")

    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None:
        voto = "approve" if aprovado else "wait-for-author"
        codigo, out, err = await rodar(
            self.cwd, "az", "repos", "pr", "set-vote", "--id", numero_do_pr(pr.url), "--vote", voto, *self._comuns()
        )
        if codigo != 0:
            raise HostErro(f"az repos pr set-vote: {err or out}")

    async def ler_issue(self, numero: str) -> Issue:
        codigo, out, err = await rodar(self.cwd, "az", "boards", "work-item", "show", "--id", numero, *self._comuns())
        if codigo != 0:
            raise HostErro(f"az boards work-item show: {err or out}")
        campos = json.loads(out).get("fields") or {}
        url = f"https://dev.azure.com/{self.org}/{self.projeto}/_workitems/edit/{numero}"
        corpo = re.sub(r"<[^>]+>", "", campos.get("System.Description") or "")
        return Issue(numero, campos.get("System.Title", ""), corpo.strip(), url)

    async def comentar_issue(self, numero: str, texto: str) -> None:
        codigo, out, err = await rodar(
            self.cwd, "az", "boards", "work-item", "update", "--id", numero, "--discussion", texto, *self._comuns()
        )
        if codigo != 0:
            raise HostErro(f"az boards work-item update: {err or out}")

    async def estado(self, pr: PullRequest) -> str:
        codigo, out, err = await rodar(
            self.cwd,
            "az",
            "repos",
            "pr",
            "show",
            "--id",
            numero_do_pr(pr.url),
            "--query",
            "status",
            *self._comuns(),
        )
        if codigo != 0:
            raise HostErro(f"az repos pr show: {err or out}")
        try:
            status = json.loads(out)
        except ValueError as exc:
            raise HostErro(f"az repos pr show devolveu algo inesperado: {out[:200]}") from exc
        return {"completed": "mergeado", "abandoned": "fechado"}.get(status, "aberto")

    async def merge(self, pr: PullRequest) -> bool:
        codigo, _, _ = await rodar(
            self.cwd,
            "az",
            "repos",
            "pr",
            "update",
            "--id",
            numero_do_pr(pr.url),
            "--status",
            "completed",
            *self._comuns(),
        )
        return codigo == 0
