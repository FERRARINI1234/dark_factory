from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from dark_factory.git_svc.worktrees import GitErro, Worktrees, git
from dark_factory.quality.gates import ResultadoGate

Verificador = Callable[[Path], Awaitable["ResultadoGate | None"]]


@dataclass(frozen=True, slots=True)
class ResultadoIntegracao:
    commit: str | None
    conflitos: tuple[str, ...] = ()
    gate: ResultadoGate | None = None

    @property
    def gate_falhou(self) -> bool:
        return self.gate is not None and not self.gate.ok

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
        self._lock_base = asyncio.Lock()

    async def atualizar_base(self, branch_base: str) -> None:
        """Fetch da base no clone bare, um de cada vez (fetches simultâneos disputam o lock da ref)."""
        async with self._lock_base:
            await self.worktrees.atualizar_base(branch_base)

    async def preparar_executor(self, spec_id: str, branch_base: str, nome: str, manter: bool) -> Path:
        """Integração da spec (nascendo da base atual) e worktree do executor, sob o lock da spec.
        Com `manter`, um worktree que já existe fica como está (tarefa devolvida ou retomada)."""
        async with self._locks[spec_id]:
            if not self.worktrees.pasta(spec_id, "integracao").exists():
                await self.atualizar_base(branch_base)
            await self.worktrees.preparar_integracao(spec_id, branch_base)
            pasta = self.worktrees.pasta(spec_id, nome)
            if manter and pasta.exists():
                return pasta
            return await self.worktrees.preparar_executor(spec_id, nome)

    async def integrar_tarefa(
        self,
        spec_id: str,
        tarefa_id: str,
        titulo: str,
        executor: str,
        autor: Autor,
        verificar: Verificador | None = None,
    ) -> ResultadoIntegracao:
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            if await self.worktrees.rebase_em_andamento(spec_id):
                raise GitErro("a spec está sincronizando com a base; aguarde a conclusão da sincronização")
            if await self._conflitos(spec_id):
                raise GitErro("há uma integração com conflito em aberto nesta spec; conclua-a antes")
            await self._limpar(pasta)
            branch = self.worktrees.branch(spec_id, executor)
            await git(pasta, *await self._identidade(pasta), "merge", "--squash", branch, checar=False)
            conflitos = await self._conflitos(spec_id)
            if conflitos:
                await self.worktrees.marcar_integrado(spec_id, executor)
                return ResultadoIntegracao(commit=None, conflitos=conflitos)
            r = await self._verificar_commitar(spec_id, tarefa_id, titulo, autor, verificar)
            if r.commit:
                await self.worktrees.marcar_integrado(spec_id, executor)
            return r

    async def trabalho_pendente(self, spec_id: str, nome: str) -> list[str]:
        async with self._locks[spec_id]:
            return await self.worktrees.trabalho_pendente(spec_id, nome)

    async def concluir_integracao(
        self, spec_id: str, tarefa_id: str, titulo: str, autor: Autor, verificar: Verificador | None = None
    ) -> ResultadoIntegracao:
        async with self._locks[spec_id]:
            pendentes = await self._conflitos(spec_id)
            if pendentes:
                return ResultadoIntegracao(commit=None, conflitos=pendentes)
            return await self._verificar_commitar(spec_id, tarefa_id, titulo, autor, verificar)

    async def _verificar_commitar(
        self, spec_id: str, tarefa_id: str, titulo: str, autor: Autor, verificar: Verificador | None
    ) -> ResultadoIntegracao:
        """Gate entre o squash e o commit: se falhar, desfaz o squash e nada entra na integração."""
        pasta = self.worktrees.pasta(spec_id, "integracao")
        await git(pasta, "add", "-A")
        if not (await git(pasta, "diff", "--cached", "--name-only")).strip():
            raise GitErro(f"{tarefa_id}: nenhuma mudança para integrar")
        gate = await verificar(pasta) if verificar else None
        if gate is not None and not gate.ok:
            await self._limpar(pasta)
            return ResultadoIntegracao(commit=None, gate=gate)
        commit = await self._commitar(spec_id, tarefa_id, titulo, autor)
        await git(pasta, "clean", "-qfd")  # artefatos do gate (cache de testes etc.) não ficam para a próxima
        return ResultadoIntegracao(commit=commit, gate=gate)

    @staticmethod
    async def _limpar(pasta: Path) -> None:
        await git(pasta, "reset", "-q", "--hard", "HEAD")
        await git(pasta, "clean", "-qfd")

    async def sincronizar_com_base(self, spec_id: str, branch_base: str) -> ResultadoSincronizacao:
        """Rebase da integração na base (já atualizada). Com conflito, o rebase fica parado para ser resolvido."""
        async with self._locks[spec_id]:
            pasta = self.worktrees.pasta(spec_id, "integracao")
            if not await self.worktrees.rebase_em_andamento(spec_id):
                await self._limpar(pasta)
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
        """Commita o que já está no índice (o gate pode ter criado arquivos que não devem entrar)."""
        pasta = self.worktrees.pasta(spec_id, "integracao")
        identidade = await self._identidade(pasta)
        mensagem = f"{tarefa_id}: {titulo}\n\nFactory-Task: {tarefa_id}"
        await git(pasta, *identidade, "commit", "-q", f"--author={autor.nome} <{autor.email}>", "-m", mensagem)
        return (await git(pasta, "rev-parse", "HEAD")).strip()
