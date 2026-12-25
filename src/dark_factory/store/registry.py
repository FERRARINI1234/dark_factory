from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dark_factory.store.frontmatter_io import read_md, write_md


def home() -> Path:
    return Path(os.environ.get("DARK_FACTORY_HOME", Path.home() / ".dark_factory"))


@dataclass(frozen=True, slots=True)
class Registry:
    ui_port: int = 7800
    mcp_port: int = 7801
    factories: tuple[Path, ...] = ()


def load() -> Registry:
    file = home() / "FACTORIES.md"
    if not file.exists():
        return Registry()
    meta, _ = read_md(file)
    return Registry(
        ui_port=int(meta.get("ui_port", 7800)),
        mcp_port=int(meta.get("mcp_port", 7801)),
        factories=tuple(Path(p).expanduser() for p in meta.get("factories") or ()),
    )


def save(record: Registry) -> None:
    meta = {
        "ui_port": record.ui_port,
        "mcp_port": record.mcp_port,
        "factories": [str(p) for p in record.factories],
    }
    write_md(home() / "FACTORIES.md", meta, "# Factories registered in dark_factory\n")


def register_factory(root: Path) -> Registry:
    current = load()
    root = root.resolve()
    if root in current.factories:
        return current
    updated = Registry(current.ui_port, current.mcp_port, (*current.factories, root))
    save(updated)
    return updated
