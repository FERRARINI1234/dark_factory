"""Writes knowledge notes to disk for the tests."""

from __future__ import annotations

from pathlib import Path


def note(root: Path, id: str, body: str = "", **meta: object) -> Path:
    """Writes `knowledge/<id>.md` under `root` with front matter `meta` and `body`."""
    path = root / "knowledge" / f"{id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"{k}: {v!r}" if isinstance(v, str) else f"{k}: {list(v) if isinstance(v, tuple) else v}"
        for k, v in meta.items()
    ]
    header = "---\n" + "\n".join(lines) + "\n---\n" if meta else ""
    path.write_text(header + body, encoding="utf-8")
    return path
