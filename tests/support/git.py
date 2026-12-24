"""Helpers de git para preparar e inspecionar repositórios nos testes."""

from __future__ import annotations

import subprocess
from pathlib import Path

IDENTIDADE = ("-c", "user.name=dev", "-c", "user.email=dev@example.invalid")
"""Autor fixo dos commits feitos pelos testes (não depende do git config da máquina)."""


def git(pasta: Path, *args: str) -> str:
    """Roda `git args` em `pasta` e devolve a saída; falha o teste se o git falhar."""
    return subprocess.run(["git", *args], cwd=pasta, check=True, capture_output=True, text=True).stdout


def commitar_tudo(pasta: Path, mensagem: str = "wip") -> None:
    """`git add -A` seguido de commit com a identidade dos testes."""
    git(pasta, "add", "-A")
    git(pasta, *IDENTIDADE, "commit", "-q", "-m", mensagem)


def commitar(pasta: Path, arquivo: str, conteudo: str, mensagem: str = "wip") -> None:
    """Escreve `arquivo` em `pasta` e commita tudo o que mudou."""
    (pasta / arquivo).write_text(conteudo)
    commitar_tudo(pasta, mensagem)


def commit_externo(remoto: Path, clone: Path, arquivo: str, conteudo: str = "x = 1\n") -> None:
    """Alguém de fora da fábrica clona `remoto` em `clone`, commita `arquivo` e dá push na main.

    A mensagem do commit é `externo: <arquivo>`, para os testes reconhecerem o commit no log.
    """
    git(remoto.parent, "clone", "-q", str(remoto), str(clone))
    commitar(clone, arquivo, conteudo, f"externo: {arquivo}")
    git(clone, "push", "-q", "origin", "main")


def log_main(repo: Path) -> list[str]:
    """Assuntos dos commits da main de `repo`, do mais novo para o mais antigo."""
    return git(repo, "log", "--format=%s", "main").splitlines()


def arquivo_na_main(repo: Path, caminho: str) -> str:
    """Conteúdo de `caminho` na main de `repo`."""
    return git(repo, "show", f"main:{caminho}")


def pasta_de_trabalho(resposta_iniciar_tarefa: str) -> Path:
    """Extrai o worktree da resposta de `iniciar_tarefa` ("Trabalhe em: <pasta> (branch ...)")."""
    return Path(resposta_iniciar_tarefa.split("Trabalhe em: ")[1].split(" (branch")[0])
