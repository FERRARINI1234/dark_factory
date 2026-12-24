"""Escreve notas de cérebro em disco para os testes."""

from __future__ import annotations

from pathlib import Path


def nota(raiz: Path, id: str, corpo: str = "", **meta: object) -> Path:
    """Grava `cerebro/<id>.md` dentro de `raiz` com o frontmatter `meta` e o `corpo`."""
    caminho = raiz / "cerebro" / f"{id}.md"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    linhas = [
        f"{k}: {v!r}" if isinstance(v, str) else f"{k}: {list(v) if isinstance(v, tuple) else v}"
        for k, v in meta.items()
    ]
    frente = "---\n" + "\n".join(linhas) + "\n---\n" if meta else ""
    caminho.write_text(frente + corpo, encoding="utf-8")
    return caminho
