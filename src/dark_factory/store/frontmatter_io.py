from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import frontmatter


def read_md_text(text: str) -> tuple[dict[str, Any], str]:
    post = frontmatter.loads(text)
    return dict(post.metadata), post.content


def read_md(path: Path) -> tuple[dict[str, Any], str]:
    post = frontmatter.loads(path.read_text(encoding="utf-8"))
    return dict(post.metadata), post.content


def write_md(path: Path, meta: dict[str, Any], body: str) -> None:
    """Writes atomically (tmp + rename). Synchronous on purpose: in the orchestrator's asyncio loop it runs
    without a suspension point, so two writes never interleave."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = frontmatter.dumps(frontmatter.Post(body, **meta), sort_keys=False)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text.rstrip() + "\n", encoding="utf-8")
    os.replace(tmp, path)


def append_section(path: Path, line: str) -> None:
    meta, body = read_md(path)
    write_md(path, meta, body.rstrip() + "\n" + line.rstrip() + "\n")
