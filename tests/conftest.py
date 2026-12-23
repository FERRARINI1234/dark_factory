"""Fixtures compartilhados por toda a suíte. Veja `tests/README.md` para quando usar cada um."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

import pytest

from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.base import VARIAVEL_PERSONA
from dark_factory.store.factory_store import FactoryStore
from tests.support.bancada import Bancada
from tests.support.equipe import fabrica_com_equipe
from tests.support.git import commitar, git
from tests.support.orquestracao import Cena, CriarFluxo, MontarCena, Roteiro, fluxo_nulo, montar

PASTA_TESTES = Path(__file__).parent
CAMADAS = ("unit", "integration", "e2e")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marca cada teste com a camada da pasta (`-m unit`, `-m "not e2e"`) e pula `posix`/`linux` fora deles."""
    fora_de_posix = pytest.mark.skip(reason="usa sinais e grupos de processo POSIX")
    fora_de_linux = pytest.mark.skip(reason="lê /proc, que só existe no Linux")
    for item in items:
        camada = item.path.relative_to(PASTA_TESTES).parts[0]
        if camada in CAMADAS:
            item.add_marker(camada)
        if "posix" in item.keywords and os.name != "posix":
            item.add_marker(fora_de_posix)
        if "linux" in item.keywords and not sys.platform.startswith("linux"):
            item.add_marker(fora_de_linux)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isola cada teste do ambiente de quem roda a suíte (autouse).

    `DARK_FACTORY_HOME` aponta para `tmp_path/home` (registro de fábricas e token de admin) e
    `DARK_FACTORY_PERSONA` é removida: a suíte passa mesmo rodando dentro da sessão de uma persona.
    """
    pasta = tmp_path / "home"
    monkeypatch.setenv("DARK_FACTORY_HOME", str(pasta))
    monkeypatch.delenv(VARIAVEL_PERSONA, raising=False)
    return pasta


@pytest.fixture(scope="session")
def _modelo_do_repo_remoto(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Criado uma vez por sessão; cada teste recebe uma cópia própria em `repo_remoto`."""
    raiz = tmp_path_factory.mktemp("modelo")
    remoto = raiz / "remoto.git"
    git(raiz, "init", "-q", "--bare", "-b", "main", str(remoto))
    semente = raiz / "semente"
    git(raiz, "clone", "-q", str(remoto), str(semente))
    (semente / "pyproject.toml").write_text('[project]\nname = "alvo"\nversion = "0.1.0"\n')
    commitar(semente, "app.py", "print('oi')\n", "init")
    git(semente, "push", "-q", "origin", "main")
    return remoto


@pytest.fixture
def repo_remoto(tmp_path: Path, _modelo_do_repo_remoto: Path) -> Path:
    """Repositório "remoto" bare, só deste teste, com um commit inicial (`init`) na main: `pyproject.toml`
    e `app.py`. É o repositório alvo das fábricas e o destino dos merges."""
    remoto = tmp_path / "remoto.git"
    shutil.copytree(_modelo_do_repo_remoto, remoto)
    return remoto


@pytest.fixture
def fabrica(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    """Fábrica com a equipe padrão (Sofia, Diego, Otto), sem clonar o repositório alvo."""
    return fabrica_com_equipe(tmp_path / "fab", repo_remoto)


@pytest.fixture
async def fabrica_clonada(fabrica: FactoryStore, repo_remoto: Path) -> FactoryStore:
    """A `fabrica` com o repositório alvo já clonado: pronta para criar worktrees e integrar tarefas."""
    await Worktrees(fabrica.raiz).clonar(str(repo_remoto))
    return fabrica


@pytest.fixture
async def bancada(tmp_path: Path, repo_remoto: Path) -> Bancada:
    """Ferramentas e fluxo real de spec, sem orquestrador. Veja `tests.support.bancada`."""
    return await Bancada.montar(tmp_path, repo_remoto)


@pytest.fixture
async def montar_cena() -> AsyncIterator[MontarCena]:
    """Fábrica de `Cena`s (orquestrador com roteiros); para todos os orquestradores no fim do teste.

    Mesmos argumentos de `tests.support.orquestracao.montar`.
    """
    cenas: list[Cena] = []

    def _montar(
        store: FactoryStore,
        roteiros: Mapping[str, Roteiro] | None = None,
        *,
        padrao: Roteiro | None = None,
        fluxo: CriarFluxo = fluxo_nulo,
    ) -> Cena:
        cena = montar(store, roteiros or {}, padrao=padrao, fluxo=fluxo)
        cenas.append(cena)
        return cena

    yield _montar
    for cena in cenas:
        await cena.orq.parar()
