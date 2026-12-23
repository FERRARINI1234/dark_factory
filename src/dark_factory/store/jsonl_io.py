from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def acrescentar(caminho: Path, registro: dict[str, Any]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("a", encoding="utf-8") as arq:
        arq.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")


def ler(caminho: Path) -> Iterator[dict[str, Any]]:
    if not caminho.exists():
        return
    with caminho.open(encoding="utf-8") as arq:
        for linha in arq:
            if linha.strip():
                yield json.loads(linha)
