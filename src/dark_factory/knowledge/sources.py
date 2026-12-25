"""Where knowledge documents come from: the factory `knowledge/`, the agents, external knowledge bases and the
target repository."""

from __future__ import annotations

import fnmatch
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from dark_factory.store.frontmatter_io import read_md

REPO_DOCS = (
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
class Document:
    id: str
    region: str
    text: str
    default_kind: str = "note"
    description: str | None = None
    path: Path | None = None
    """Path on disk when the document is a factory or knowledge base file (None for the target repository)."""


def from_knowledge(factory_root: Path) -> Iterator[Document]:
    base = factory_root / "knowledge"
    for file in sorted(base.rglob("*.md")) if base.exists() else ():
        ident = file.relative_to(base).with_suffix("").as_posix()
        yield Document(ident, "knowledge", file.read_text("utf-8"), path=file)


def of_agents(factory_root: Path) -> Iterator[Document]:
    for file in sorted((factory_root / "agents").glob("*/AGENT.md")):
        meta, body = read_md(file)
        title = f"{meta.get('name', file.parent.name)} ({meta.get('title', 'agent')})"
        text = f"---\nkind: agent\ntitle: {yaml.safe_dump(title).strip()}\n---\n{body}"
        yield Document(f"agents/{file.parent.name}", "agents", text, "agent", path=file)


def _kb_name(folder: Path) -> str:
    return folder.name.strip().lower().replace(" ", "-") or "kb"


def of_kb(folder: Path) -> Iterator[Document]:
    """A read-only external knowledge base: loose Markdown or the domain layout (`_domain.yaml` + `index.md`)."""
    name = _kb_name(folder)
    for file in sorted(folder.rglob("*.md")):
        rel = file.relative_to(folder).with_suffix("").as_posix()
        description = None
        domain_file = file.parent / "_domain.yaml"
        if file.name == "index.md" and domain_file.exists():
            try:
                data = yaml.safe_load(domain_file.read_text("utf-8")) or {}
                description = str(data.get("description") or "") or None
            except yaml.YAMLError:
                description = None
        yield Document(f"kb:{name}/{rel}", f"kb:{name}", file.read_text("utf-8"), description=description, path=file)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def _is_doc(path: str) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in REPO_DOCS)


def from_repo(repo_bare: Path, branch: str) -> tuple[str, list[Document]]:
    """The target repository docs, read from the base branch of the bare clone. Returns (commit, documents)."""
    if not repo_bare.exists():
        return "", []
    commit = _git(repo_bare, "rev-parse", "--verify", "-q", branch).strip()
    if not commit:
        return "", []
    docs = []
    for path in _git(repo_bare, "ls-tree", "-r", "--name-only", commit).splitlines():
        if _is_doc(path):
            text = _git(repo_bare, "show", f"{commit}:{path}")
            ident = path[: -len(".md")] if path.endswith(".md") else path
            docs.append(Document(f"repo:{ident}", "repo", text))
    return commit, docs
