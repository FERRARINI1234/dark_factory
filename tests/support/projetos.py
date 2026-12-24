"""Repositórios alvo e fábricas criadas pelo quickstart, para os testes de CLI que juntam várias fábricas."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dark_factory.admin import quickstart as qs
from dark_factory.store.factory_store import FactoryStore


def repo_alvo(pasta: Path, arquivo: str = "pyproject.toml") -> Path:
    """Repositório git com `arquivo` (que decide o gate detectado) e um commit na main."""
    pasta.mkdir(parents=True)
    (pasta / arquivo).write_text("x\n")
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "inicio"]):
        subprocess.run(["git", "-C", str(pasta), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)
    return pasta


async def fabrica_quickstart(tmp_path: Path, nome: str) -> FactoryStore:
    """Fábrica `nome` em tmp_path/fab-<nome>, com o alvo em tmp_path/alvo-<nome>, registrada nesta HOME."""
    repo = repo_alvo(tmp_path / f"alvo-{nome.lower()}")
    return await qs.executar(qs.Plano(repo=str(repo), nome=nome, pasta=tmp_path / f"fab-{nome.lower()}"))


def sem_clis_de_provedor(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """Sem CLIs de provedor (o doctor e a detecção não chamam binários reais) e HOME isolado."""
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)
    monkeypatch.setattr("dark_factory.admin.quickstart.shutil.which", lambda _: None)
    monkeypatch.setenv("HOME", str(home))
