"""Target repositories and factories created by quickstart, for CLI tests that combine several factories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dark_factory.admin import quickstart as qs
from dark_factory.store.factory_store import FactoryStore


def target_repo(folder: Path, file: str = "pyproject.toml") -> Path:
    """Git repository with `file` (which decides the detected checks) and one commit on main."""
    folder.mkdir(parents=True)
    (folder / file).write_text("x\n")
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "start"]):
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)
    return folder


async def factory_quickstart(tmp_path: Path, name: str) -> FactoryStore:
    """Factory `name` in tmp_path/factory-<name>, with its target in tmp_path/target-<name>, registered in this HOME."""
    repo = target_repo(tmp_path / f"target-{name.lower()}")
    return await qs.run(qs.Plan(repo=str(repo), name=name, folder=tmp_path / f"factory-{name.lower()}"))


def without_provider_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """No provider CLIs (doctor and detection do not call real binaries) and an isolated HOME."""
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)
    monkeypatch.setattr("dark_factory.admin.quickstart.shutil.which", lambda _: None)
    monkeypatch.setenv("HOME", str(home))
