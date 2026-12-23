from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dark_factory.store.factory_store import FactoryStore


def _run(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo_remoto(tmp_path: Path) -> Path:
    """Repositório 'remoto' bare com um commit inicial em main."""
    remoto = tmp_path / "remoto.git"
    _run(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(remoto))
    trabalho = tmp_path / "seed"
    _run(tmp_path, "git", "clone", "-q", str(remoto), str(trabalho))
    (trabalho / "pyproject.toml").write_text('[project]\nname = "alvo"\nversion = "0.1.0"\n')
    (trabalho / "app.py").write_text("print('oi')\n")
    _run(trabalho, "git", "add", "-A")
    _run(trabalho, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    _run(trabalho, "git", "push", "-q", "origin", "main")
    return remoto


@pytest.fixture
async def store_api(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    from dark_factory.git_svc.worktrees import Worktrees
    from tests.fakes import fabrica_com_equipe

    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    await Worktrees(s.raiz).clonar(str(repo_remoto))
    return s
