from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from dark_factory.git_svc.worktrees import GitErro, Worktrees, git


@dataclass(frozen=True, slots=True)
class ResultadoIntegracao:
    commit: str | None
    conflitos: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.commit is not None


@dataclass(frozen=True, slots=True)
class ResultadoSincronizacao:
    conflitos: tuple[str, ...] = ()
    head: str | None = None

    @property
    def ok(self) -> bool:
        return not self.conflitos


@dataclass(frozen=True, slots=True)
class Autor:
    nome: str
    email: str


class Integracao:
    """Aplica a regra 1 tarefa = 1 commit: squash da branch do executor na integração da spec."""

    def __init__(self, worktrees: Worktrees) -> None:
        self.worktrees = worktrees
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def integrar_tarefa(
        self, spec_id: str, tarefa_id: str, titulo: str, executor: str, autor: Autor
    ) -> ResultadoIntegracao:
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            if await self.worktrees.rebase_em_andamento(spec_id):
                raise GitErro("a spec está sincronizando com a base; aguarde a conclusão da sincronização")
            if await self._conflitos(spec_id):
                raise GitErro("há uma integração com conflito em aberto nesta spec; conclua-a antes")
            branch = self.worktrees.branch(spec_id, executor)
            await git(pasta, "merge", "--squash", branch, checar=False)
            conflitos = await self._conflitos(spec_id)
            if conflitos:
                return ResultadoIntegracao(commit=None, conflitos=conflitos)
            return ResultadoIntegracao(commit=await self._commitar(spec_id, tarefa_id, titulo, autor))

    async def concluir_integracao(self, spec_id: str, tarefa_id: str, titulo: str, autor: Autor) -> ResultadoIntegracao:
        async with self._locks[spec_id]:
            pendentes = await self._conflitos(spec_id)
            if pendentes:
                return ResultadoIntegracao(commit=None, conflitos=pendentes)
            return ResultadoIntegracao(commit=await self._commitar(spec_id, tarefa_id, titulo, autor))

    async def sincronizar_com_base(self, spec_id: str, branch_base: str) -> ResultadoSincronizacao:
        """Rebase da integração na base (já atualizada). Com conflito, o rebase fica parado para ser resolvido."""
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            if not await self.worktrees.rebase_em_andamento(spec_id):
                await git(pasta, "reset", "-q", "--hard", "HEAD")
                await git(pasta, "clean", "-qfd")
                await git(pasta, *await self._identidade(pasta), "rebase", "-q", branch_base, checar=False)
            return await self._estado_sincronizacao(spec_id)

    async def continuar_sincronizacao(self, spec_id: str) -> ResultadoSincronizacao:
        """Depois que os conflitos foram resolvidos e adicionados (git add), segue o rebase."""
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            pendentes = await self._conflitos(spec_id)
            if pendentes or not await self.worktrees.rebase_em_andamento(spec_id):
                return await self._estado_sincronizacao(spec_id)
            identidade = await self._identidade(pasta)
            await git(pasta, *identidade, "-c", "core.editor=true", "rebase", "--continue", checar=False)
            return await self._estado_sincronizacao(spec_id)

    async def _estado_sincronizacao(self, spec_id: str) -> ResultadoSincronizacao:
        pasta = self.worktrees.pasta(spec_id, "integracao")
        conflitos = await self._conflitos(spec_id)
        if not conflitos and await self.worktrees.rebase_em_andamento(spec_id):
            raise GitErro("o rebase parou sem conflito de arquivo; veja git status no worktree de integração")
        head = None if conflitos else (await git(pasta, "rev-parse", "HEAD")).strip()
        return ResultadoSincronizacao(conflitos, head)

    @staticmethod
    async def _identidade(pasta: Path) -> list[str]:
        if (await git(pasta, "config", "user.name", checar=False)).strip():
            return []
        return ["-c", "user.name=dark_factory", "-c", "user.email=dark_factory@localhost"]

    async def descartar_integracao(self, spec_id: str) -> None:
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            await git(pasta, "reset", "-q", "--hard", "HEAD")
            await git(pasta, "clean", "-qfd")

    async def commits_da_spec(self, spec_id: str, branch_base: str) -> list[str]:
        pasta = self.worktrees.pasta(spec_id, "integracao")
        saida = await git(pasta, "log", "--format=%s", f"{branch_base}..HEAD")
        return saida.splitlines()

    async def _conflitos(self, spec_id: str) -> tuple[str, ...]:
        pasta = self.worktrees.pasta(spec_id, "integracao")
        saida = await git(pasta, "diff", "--name-only", "--diff-filter=U")
        return tuple(saida.split())

    async def _commitar(self, spec_id: str, tarefa_id: str, titulo: str, autor: Autor) -> str:
        pasta = self.worktrees.pasta(spec_id, "integracao")
        await git(pasta, "add", "-A")
        if not (await git(pasta, "diff", "--cached", "--name-only")).strip():
            raise GitErro(f"{tarefa_id}: nenhuma mudança para integrar")
        identidade = await self._identidade(pasta)
        mensagem = f"{tarefa_id}: {titulo}\n\nFactory-Task: {tarefa_id}"
        await git(pasta, *identidade, "commit", "-q", f"--author={autor.nome} <{autor.email}>", "-m", mensagem)
        return (await git(pasta, "rev-parse", "HEAD")).strip()
