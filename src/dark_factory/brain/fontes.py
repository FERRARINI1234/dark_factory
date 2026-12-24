"""De onde vêm os documentos do cérebro: o `cerebro/` da fábrica, as personas, as KBs externas e o repositório alvo."""

from __future__ import annotations

import fnmatch
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from dark_factory.store.frontmatter_io import ler_md

DOCS_DO_REPO = (
    "README*.md",
    "CLAUDE.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "docs/*.md",
    "docs/**/*.md",
    "adr/*.md",
    "adr/**/*.md",
    ".cursor/rules/*",
)


@dataclass(frozen=True, slots=True)
class Documento:
    id: str
    regiao: str
    texto: str
    tipo_padrao: str = "nota"
    descricao: str | None = None
    caminho: Path | None = None
    """Caminho no disco quando o documento é um arquivo da fábrica ou de uma KB (None para o repositório alvo)."""


def do_cerebro(raiz_fabrica: Path) -> Iterator[Documento]:
    base = raiz_fabrica / "cerebro"
    for arq in sorted(base.rglob("*.md")) if base.exists() else ():
        ident = arq.relative_to(base).with_suffix("").as_posix()
        yield Documento(ident, "cerebro", arq.read_text("utf-8"), caminho=arq)


def das_personas(raiz_fabrica: Path) -> Iterator[Documento]:
    for arq in sorted((raiz_fabrica / "personas").glob("*/PERSONA.md")):
        meta, corpo = ler_md(arq)
        titulo = f"{meta.get('nome', arq.parent.name)} ({meta.get('funcao', 'persona')})"
        texto = f"---\ntipo: persona\ntitulo: {yaml.safe_dump(titulo).strip()}\n---\n{corpo}"
        yield Documento(f"personas/{arq.parent.name}", "personas", texto, "persona", caminho=arq)


def _nome_da_kb(pasta: Path) -> str:
    return pasta.name.strip().lower().replace(" ", "-") or "kb"


def da_kb(pasta: Path) -> Iterator[Documento]:
    """Uma KB externa, só leitura. Aceita Markdown solto e o formato de domínio (`_domain.yaml` + `index.md`)."""
    nome = _nome_da_kb(pasta)
    for arq in sorted(pasta.rglob("*.md")):
        rel = arq.relative_to(pasta).with_suffix("").as_posix()
        descricao = None
        dominio = arq.parent / "_domain.yaml"
        if arq.name == "index.md" and dominio.exists():
            try:
                dados = yaml.safe_load(dominio.read_text("utf-8")) or {}
                descricao = str(dados.get("description") or dados.get("descricao") or "") or None
            except yaml.YAMLError:
                descricao = None
        yield Documento(f"kb:{nome}/{rel}", f"kb:{nome}", arq.read_text("utf-8"), descricao=descricao, caminho=arq)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def _e_doc(caminho: str) -> bool:
    return any(fnmatch.fnmatch(caminho, padrao) for padrao in DOCS_DO_REPO)


def do_repo(repo_bare: Path, branch: str) -> tuple[str, list[Documento]]:
    """A documentação do repositório alvo, lida da branch base do clone bare. Devolve (commit, documentos)."""
    if not repo_bare.exists():
        return "", []
    commit = _git(repo_bare, "rev-parse", "--verify", "-q", branch).strip()
    if not commit:
        return "", []
    docs = []
    for caminho in _git(repo_bare, "ls-tree", "-r", "--name-only", commit).splitlines():
        if _e_doc(caminho):
            texto = _git(repo_bare, "show", f"{commit}:{caminho}")
            ident = caminho[: -len(".md")] if caminho.endswith(".md") else caminho
            docs.append(Documento(f"repo:{ident}", "repo", texto))
    return commit, docs
