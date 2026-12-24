from __future__ import annotations

import json
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.git_svc.worktrees import git
from dark_factory.host_svc.base import HostErro, Issue, PedidoPR, numero_do_pr, rodar


class LocalHost:
    """Repositório alvo sem host de PR (caminho local ou bare): o PR é um registro em .runtime/prs e o merge
    é um fast-forward da branch base no remoto."""

    nome = "local"

    def __init__(self, repo_bare: Path, runtime: Path) -> None:
        self.repo = repo_bare
        self.pasta = runtime / "prs"

    def _arquivo(self, pr: PullRequest) -> Path:
        return self.pasta / f"{numero_do_pr(pr.url)}.json"

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest:
        self.pasta.mkdir(parents=True, exist_ok=True)
        numero = len(list(self.pasta.glob("*.json"))) + 1
        pr = PullRequest(url=f"local://pr/{numero}", status="aberto")
        dados = {"branch": pedido.branch, "base": pedido.base, "titulo": pedido.titulo, "corpo": pedido.corpo}
        self._arquivo(pr).write_text(json.dumps({**dados, "revisoes": []}, ensure_ascii=False, indent=2))
        return pr

    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None:
        dados = json.loads(self._arquivo(pr).read_text())
        dados["revisoes"].append({"aprovado": aprovado, "comentarios": comentarios})
        self._arquivo(pr).write_text(json.dumps(dados, ensure_ascii=False, indent=2))

    async def ler_issue(self, numero: str) -> Issue:
        raise HostErro("o host local não tem issues")

    async def comentar_issue(self, numero: str, texto: str) -> None:
        raise HostErro("o host local não tem issues")

    async def estado(self, pr: PullRequest) -> str:
        """Mergeado quando a branch do PR já está contida na base do remoto (alguém fez o merge por fora)."""
        dados = json.loads(self._arquivo(pr).read_text())
        if dados.get("fechado"):
            return "fechado"
        base = dados["base"]
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{base}:refs/heads/{base}")
        codigo, _, _ = await rodar(self.repo, "git", "merge-base", "--is-ancestor", dados["branch"], base)
        return "mergeado" if codigo == 0 else "aberto"

    async def merge(self, pr: PullRequest) -> bool:
        dados = json.loads(self._arquivo(pr).read_text())
        codigo, _, _ = await rodar(self.repo, "git", "push", "-q", "origin", f"{dados['branch']}:{dados['base']}")
        if codigo != 0:
            return False
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{dados['base']}:refs/heads/{dados['base']}")
        return True
