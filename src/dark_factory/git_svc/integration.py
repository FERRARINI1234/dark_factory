from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from dark_factory.git_svc.worktrees import GitErro, Worktrees, git, git_ok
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
    reescreveu: bool = False
    """O rebase trocou os commits da spec (a base tinha andado): os SHAs antigos deixaram de existir."""

    @property
    def ok(self) -> bool:
        return not self.conflitos


@dataclass(frozen=True, slots=True)
class CommitInfo:
    """Um commit como o lineage guarda: o bastante para mostrá-lo depois que worktrees e branches sumirem."""

    sha: str
    tarefa: str | None
    mensagem: str
    autor: str
    adicionadas: int
    removidas: int
    arquivos: tuple[str, ...]

    def como_dict(self) -> dict[str, object]:
        return {**asdict(self), "arquivos": list(self.arquivos)}


SEPARADOR = "\x1e"
CAMPO = "\x1f"
FORMATO = f"{SEPARADOR}%H{CAMPO}%an{CAMPO}%s{CAMPO}%(trailers:key=Factory-Task,valueonly,separator=%x2C)"
SEM_ASPAS = ("-c", "core.quotePath=false")
"""Caminhos com acento saem como estão, não entre aspas com octal."""


def ler_log(saida: str) -> list[CommitInfo]:
    """Lê `git log --numstat --format=FORMATO`: cabeçalho por commit e, abaixo, `+ - arquivo` por arquivo."""
    commits = []
    for bloco in saida.split(SEPARADOR)[1:]:
        cabecalho, _, numstat = bloco.partition("\n")
        sha, autor, mensagem, tarefa = (cabecalho.split(CAMPO) + [""] * 4)[:4]
        mais = menos = 0
        arquivos = []
        for linha in numstat.splitlines():
            partes = linha.split("\t")
            if len(partes) != 3:
                continue
            mais += int(partes[0]) if partes[0].isdigit() else 0  # binário vem como "-"
            menos += int(partes[1]) if partes[1].isdigit() else 0
            arquivos.append(partes[2])
        primeira = tarefa.split(",")[0].strip()  # commit com mais de um Factory-Task: vale o primeiro
        commits.append(CommitInfo(sha, primeira or None, mensagem, autor, mais, menos, tuple(arquivos)))
    return commits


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
            if await self.worktrees.rebase_em_andamento(spec_id):
                return replace(await self._estado_sincronizacao(spec_id), reescreveu=True)
            antes = (await git(pasta, "rev-parse", "HEAD")).strip()
            await self._limpar(pasta)
            await git(pasta, *await self._identidade(pasta), "rebase", "-q", branch_base, checar=False)
            r = await self._estado_sincronizacao(spec_id)
            return replace(r, reescreveu=r.head != antes)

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
        mensagem = f"{tarefa_id}: {titulo}\n\nFactory-Task: {tarefa_id}\nFactory-Spec: {spec_id.upper()}"
        await git(pasta, *identidade, "commit", "-q", f"--author={autor.nome} <{autor.email}>", "-m", mensagem)
        return (await git(pasta, "rev-parse", "HEAD")).strip()

    # ---------- lineage: o que gravar na linha do tempo enquanto o git ainda existe ----------
    async def descrever(self, spec_id: str, sha: str) -> CommitInfo:
        pasta = self.worktrees.pasta(spec_id, "integracao")
        return ler_log(await git(pasta, *SEM_ASPAS, "show", "--no-renames", "--numstat", f"--format={FORMATO}", sha))[0]

    async def registrados(self, spec_id: str) -> list[CommitInfo]:
        """Os commits da spec na integração, do mais antigo ao mais novo, achados pelo trailer `Factory-Spec`:
        não depende de onde a base está (depois do merge, `base..HEAD` viria vazio)."""
        pasta = self.worktrees.pasta(spec_id, "integracao")
        filtro = f"^Factory-Spec: {spec_id.upper()}$"
        saida = await git(
            pasta, *SEM_ASPAS, "log", "--reverse", "--no-renames", "--numstat", f"--format={FORMATO}", "--grep", filtro
        )
        return ler_log(saida)

    async def merge_da_base(self, spec_id: str, branch_base: str) -> str | None:
        """O commit da base que trouxe a spec: o primeiro merge commit que contém o HEAD da integração ou, sem
        merge commit (fast-forward), o próprio HEAD. None se a base ainda não contém a spec."""
        pasta = self.worktrees.pasta(spec_id, "integracao")
        head = (await git(pasta, "rev-parse", "HEAD")).strip()
        if not await git_ok(pasta, "merge-base", "--is-ancestor", head, branch_base):
            return None
        merges = (
            await git(pasta, "rev-list", "--topo-order", "--merges", "--ancestry-path", f"{head}..{branch_base}")
        ).split()
        return merges[-1] if merges else head

    async def tentativa(self, spec_id: str, nome: str) -> CommitInfo | None:
        """O que o executor entrega ao reportar a conclusão: o HEAD da branch dele e o diff contra a integração.
        None se não há commit novo (o HEAD seria um commit já integrado) ou se o git falhar: é só registro."""
        pasta = self.worktrees.pasta(spec_id, nome)
        integracao = self.worktrees.branch(spec_id, "integracao")
        try:
            if not pasta.exists() or not int((await git(pasta, "rev-list", "--count", f"{integracao}..HEAD")).strip()):
                return None
            cabecalho = await git(pasta, *SEM_ASPAS, "log", "-1", f"--format={FORMATO}", "HEAD")
            numstat = await git(pasta, *SEM_ASPAS, "diff", "--no-renames", "--numstat", f"{integracao}...HEAD")
        except (GitErro, OSError, ValueError):
            return None
        return ler_log(cabecalho.rstrip("\n") + "\n" + numstat)[0]
