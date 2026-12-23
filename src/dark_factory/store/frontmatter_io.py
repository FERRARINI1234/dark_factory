from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import frontmatter


def ler_md_texto(texto: str) -> tuple[dict[str, Any], str]:
    post = frontmatter.loads(texto)
    return dict(post.metadata), post.content


def ler_md(caminho: Path) -> tuple[dict[str, Any], str]:
    post = frontmatter.loads(caminho.read_text(encoding="utf-8"))
    return dict(post.metadata), post.content


def gravar_md(caminho: Path, meta: dict[str, Any], corpo: str) -> None:
    """Grava de forma atômica (tmp + rename). Síncrona de propósito: no loop asyncio do
    orquestrador ela roda sem ponto de suspensão, então duas escritas nunca se intercalam."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    texto = frontmatter.dumps(frontmatter.Post(corpo, **meta), sort_keys=False)
    tmp = caminho.with_name(caminho.name + ".tmp")
    tmp.write_text(texto.rstrip() + "\n", encoding="utf-8")
    os.replace(tmp, caminho)


def acrescentar_secao(caminho: Path, linha: str) -> None:
    meta, corpo = ler_md(caminho)
    gravar_md(caminho, meta, corpo.rstrip() + "\n" + linha.rstrip() + "\n")
