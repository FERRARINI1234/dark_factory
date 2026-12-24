"""Demanda de algo que ainda não existe: cria o repositório (local, GitHub ou Azure DevOps) antes da fábrica."""

from __future__ import annotations

import subprocess
from pathlib import Path

HOSTS_DE_PROJETO = ("local", "github", "azure")
GITIGNORE = """# dependências e builds
.venv/
node_modules/
dist/
build/
target/
__pycache__/
*.pyc

# ambiente e editores
.env*
.DS_Store
.idea/
.vscode/
"""


class ProjetoInvalido(ValueError):
    pass


def _git(pasta: Path, *args: str) -> str:
    saida = subprocess.run(["git", "-C", str(pasta), *args], capture_output=True, text=True, check=False)
    if saida.returncode != 0:
        raise ProjetoInvalido(f"git {' '.join(args)}: {saida.stderr.strip() or saida.stdout.strip()}")
    return saida.stdout.strip()


def _rodar(*args: str, cwd: Path) -> str:
    saida = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=False)
    if saida.returncode != 0:
        raise ProjetoInvalido(f"{args[0]} {args[1]}: {saida.stderr.strip() or saida.stdout.strip()}")
    return saida.stdout.strip()


def iniciar_local(nome: str, pasta: Path) -> Path:
    """Repositório git com um README, o .gitignore e um commit inicial na main."""
    if pasta.exists() and any(pasta.iterdir()):
        raise ProjetoInvalido(f"{pasta} já existe e não está vazia")
    pasta.mkdir(parents=True, exist_ok=True)
    _git(pasta, "init", "-q", "-b", "main")
    (pasta / "README.md").write_text(f"# {nome}\n", encoding="utf-8")
    (pasta / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    _git(pasta, "add", ".")
    _git(pasta, "commit", "-q", "-m", "chore: inicia o repositório")
    return pasta


def publicar(pasta: Path, nome: str, host: str, azure: str | None = None) -> str:
    """Cria o repositório remoto e envia a main; devolve a URL que a fábrica clona. `azure` = 'org/projeto'."""
    if host == "github":
        _rodar("gh", "repo", "create", nome, "--private", "--source", str(pasta), "--push", cwd=pasta)
        return _git(pasta, "remote", "get-url", "origin")
    if host == "azure":
        if not azure or "/" not in azure:
            raise ProjetoInvalido("para o Azure DevOps, informe --azure org/projeto")
        org, projeto = azure.split("/", 1)
        url = _rodar(
            "az",
            "repos",
            "create",
            "--name",
            nome,
            "--project",
            projeto,
            "--org",
            f"https://dev.azure.com/{org}",
            "--query",
            "remoteUrl",
            "-o",
            "tsv",
            cwd=pasta,
        )
        _git(pasta, "remote", "add", "origin", url)
        _git(pasta, "push", "-q", "-u", "origin", "main")
        return url
    return str(pasta)


def criar_repositorio(nome: str, pasta: Path, host: str = "local", azure: str | None = None) -> str:
    if host not in HOSTS_DE_PROJETO:
        raise ProjetoInvalido(f"host '{host}' inválido (use {', '.join(HOSTS_DE_PROJETO)})")
    return publicar(iniciar_local(nome, pasta), nome, host, azure)
