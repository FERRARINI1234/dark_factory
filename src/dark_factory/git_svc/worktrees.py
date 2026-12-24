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
    """Repositório alvo da fábrica: clone bare em repo/ e checkouts em worktrees/<nome>/<spec>/.

    Cada persona tem a própria pasta (`worktrees/<nome>/`), onde a sessão dela roda: os worktrees das outras
    ficam fora do alcance dela (ver isolamento)."""

    raiz_fabrica: Path

    @property
    def repo(self) -> Path:
        return self.raiz_fabrica / "repo"

    def pasta(self, spec_id: str, nome: str) -> Path:
        return self.pasta_da_persona(nome) / spec_id.lower()

    def pasta_da_persona(self, nome: str) -> Path:
        return self.raiz_fabrica / "worktrees" / nome

    async def migrar_layout(self) -> int:
        """Fábricas antigas usavam worktrees/<spec>/<nome>/: move cada worktree para worktrees/<nome>/<spec>/."""
        base = self.raiz_fabrica / "worktrees"
        movidos = 0
        for antiga in sorted(base.glob("spec-*")) if base.exists() else []:
            for wt in sorted(p for p in antiga.iterdir() if p.is_dir()):
                destino = self.pasta(antiga.name, wt.name)
                destino.parent.mkdir(parents=True, exist_ok=True)
                await git(self.repo, "worktree", "move", str(wt), str(destino))
                movidos += 1
            if not any(antiga.iterdir()):
                antiga.rmdir()
        return movidos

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
        for pasta in sorted((self.raiz_fabrica / "worktrees").glob(f"*/{spec_id.lower()}")):
            await git(self.repo, "worktree", "remove", "--force", str(pasta), checar=False)
        await git(self.repo, "worktree", "prune")
        prefixo = f"factory/{spec_id.lower()}/"
        saida = await git(self.repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefixo}")
        for branch in saida.split():
            await git(self.repo, "branch", "-D", branch)
        refs = await git(
            self.repo, "for-each-ref", "--format=%(refname)", f"refs/dark-factory/integrado/{spec_id.lower()}/"
        )
        for ref in refs.split():
            await git(self.repo, "update-ref", "-d", ref)

    @staticmethod
    def _ref_integrado(spec_id: str, nome: str) -> str:
        return f"refs/dark-factory/integrado/{spec_id.lower()}/{nome}"

    async def marcar_integrado(self, spec_id: str, nome: str) -> None:
        """Guarda até onde a branch do executor já foi integrada (o squash não deixa rastro na integração)."""
        await git(
            self.repo, "update-ref", self._ref_integrado(spec_id, nome), f"refs/heads/{self.branch(spec_id, nome)}"
        )

    async def trabalho_pendente(self, spec_id: str, nome: str) -> list[str]:
        """O que há no worktree do executor que ainda não entrou na integração: arquivos e commits."""
        pasta = self.pasta(spec_id, nome)
        if not pasta.exists():
            return []
        itens = [f"não commitado: {linha[3:]}" for linha in (await git(pasta, "status", "--porcelain")).splitlines()]
        excluir = [self.branch(spec_id, "integracao")]
        ref = self._ref_integrado(spec_id, nome)
        if await git_ok(self.repo, "rev-parse", "--verify", "-q", ref):
            excluir.append(ref)
        commits = (await git(pasta, "log", "--format=%h %s", "HEAD", "--not", *excluir)).splitlines()
        if commits:
            nomes = await git(pasta, "log", "--format=", "--name-only", "HEAD", "--not", *excluir)
            arquivos = sorted({n for n in nomes.splitlines() if n})
            itens += [f"commit {c}" for c in commits] + [f"arquivos nesses commits: {', '.join(arquivos)}"]
        return itens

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
