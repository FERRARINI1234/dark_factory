from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dark_factory.store.frontmatter_io import gravar_md, ler_md


def home() -> Path:
    return Path(os.environ.get("DARK_FACTORY_HOME", Path.home() / ".dark_factory"))


@dataclass(frozen=True, slots=True)
class Registro:
    porta_ui: int = 7800
    porta_mcp: int = 7801
    fabricas: tuple[Path, ...] = ()


def carregar() -> Registro:
    arq = home() / "FACTORIES.md"
    if not arq.exists():
        return Registro()
    meta, _ = ler_md(arq)
    return Registro(
        porta_ui=int(meta.get("porta_ui", 7800)),
        porta_mcp=int(meta.get("porta_mcp", 7801)),
        fabricas=tuple(Path(p).expanduser() for p in meta.get("fabricas") or ()),
    )


def salvar(registro: Registro) -> None:
    meta = {
        "porta_ui": registro.porta_ui,
        "porta_mcp": registro.porta_mcp,
        "fabricas": [str(p) for p in registro.fabricas],
    }
    gravar_md(home() / "FACTORIES.md", meta, "# Fábricas registradas no dark_factory\n")


def registrar_fabrica(raiz: Path) -> Registro:
    atual = carregar()
    raiz = raiz.resolve()
    if raiz in atual.fabricas:
        return atual
    novo = Registro(atual.porta_ui, atual.porta_mcp, (*atual.fabricas, raiz))
    salvar(novo)
    return novo
