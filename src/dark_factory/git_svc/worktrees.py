from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

EXCLUDES = (".cursor/", ".dark_factory/")


class GitErro(RuntimeError):
    pass


async def git(cwd: Path, *args: str, checar: bool = True) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    if checar and proc.returncode != 0:
        raise GitErro(f"git {' '.join(args)}: {err.decode().strip() or out.decode().strip()}")
    return out.decode()


async def git_ok(cwd: Path, *args: str) -> bool:
    """Roda o git e diz só se terminou com sucesso (para perguntas como merge-base --is-ancestor)."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )
    return await proc.wait() == 0


@dataclass(frozen=True, slots=True)
class Worktrees:
    """Repositório alvo da fábrica: clone bare em repo/ e checkouts em worktrees/<spec>/<nome>/."""

    raiz_fabrica: Path

    @property
    def repo(self) -> Path:
        return self.raiz_fabrica / "repo"

    def pasta(self, spec_id: str, nome: str) -> Path:
        return self.raiz_fabrica / "worktrees" / spec_id.lower() / nome

    @staticmethod
    def branch(spec_id: str, nome: str) -> str:
        return f"factory/{spec_id.lower()}/{nome}"

    async def clonar(self, url: str) -> None:
        if self.repo.exists():
            return
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        await git(self.repo.parent, "clone", "--bare", "-q", url, str(self.repo))
        info = self.repo / "info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_text("\n".join(EXCLUDES) + "\n", encoding="utf-8")

    async def atualizar_base(self, branch_base: str) -> None:
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{branch_base}:refs/heads/{branch_base}")

    async def _existe_branch(self, branch: str) -> bool:
        saida = await git(self.repo, "branch", "--list", branch)
        return bool(saida.strip())

    async def preparar_integracao(self, spec_id: str, branch_base: str) -> Path:
        destino = self.pasta(spec_id, "integracao")
        if destino.exists():
            return destino
        branch = self.branch(spec_id, "integracao")
        destino.parent.mkdir(parents=True, exist_ok=True)
        if await self._existe_branch(branch):
            await git(self.repo, "worktree", "add", "-q", str(destino), branch)
        else:
            await git(self.repo, "worktree", "add", "-q", "-b", branch, str(destino), branch_base)
        return destino

    async def preparar_executor(self, spec_id: str, nome: str) -> Path:
        """(Re)cria a branch do executor a partir da integração atual. Chamado no início de cada tarefa."""
        destino = self.pasta(spec_id, nome)
        integracao = self.branch(spec_id, "integracao")
        branch = self.branch(spec_id, nome)
        if destino.exists():
            await git(destino, "reset", "-q", "--hard")
            await git(destino, "clean", "-qfd")
            await git(destino, "checkout", "-q", "-B", branch, integracao)
            return destino
        destino.parent.mkdir(parents=True, exist_ok=True)
        await git(self.repo, "worktree", "add", "-q", "-B", branch, str(destino), integracao)
        return destino

    async def remover_spec(self, spec_id: str) -> None:
        base = self.raiz_fabrica / "worktrees" / spec_id.lower()
        if base.exists():
            for pasta in sorted(base.iterdir()):
                await git(self.repo, "worktree", "remove", "--force", str(pasta), checar=False)
            if base.exists() and not any(base.iterdir()):
                base.rmdir()
        await git(self.repo, "worktree", "prune")
        prefixo = f"factory/{spec_id.lower()}/"
        saida = await git(self.repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefixo}")
        for branch in saida.split():
            await git(self.repo, "branch", "-D", branch)

    async def publicar(self, spec_id: str) -> str:
        """Push da integração. Forçado: a branch é da fábrica e é rebaseada na base antes do PR e do merge."""
        branch = self.branch(spec_id, "integracao")
        await git(self.repo, "push", "-q", "--force", "origin", f"{branch}:{branch}")
        return branch

    async def base_avancou(self, spec_id: str, branch_base: str) -> bool:
        """True quando a base local (já atualizada) não é ancestral da integração da spec."""
        integracao = self.branch(spec_id, "integracao")
        return not await git_ok(self.repo, "merge-base", "--is-ancestor", branch_base, integracao)

    async def rebase_em_andamento(self, spec_id: str) -> bool:
        pasta = self.pasta(spec_id, "integracao")
        if not pasta.exists():
            return False
        for marca in ("rebase-merge", "rebase-apply"):
            caminho = (await git(pasta, "rev-parse", "--git-path", marca)).strip()
            if (pasta / caminho).exists():
                return True
        return False
