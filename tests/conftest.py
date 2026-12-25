"""Fixtures shared by the whole suite. See `tests/README.md` for when to use each one."""

from __future__ import annotations

import os
import shutil
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

import pytest

from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.base import AGENT_VARIABLE
from dark_factory.store.factory_store import FactoryStore
from tests.support.bench import Bench
from tests.support.git import commit_all, git
from tests.support.orchestration import BuildScene, CreateFlow, Scene, Script, build, null_flow
from tests.support.team import factory_with_team

TESTS_FOLDER = Path(__file__).parent
LAYERS = ("unit", "integration", "e2e")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marks each test with its folder layer (`-m unit`, `-m "not e2e"`) and skips `posix` tests outside POSIX."""
    outside_posix = pytest.mark.skip(reason="uses POSIX signals and process groups")
    for item in items:
        layer = item.path.relative_to(TESTS_FOLDER).parts[0]
        if layer in LAYERS:
            item.add_marker(layer)
        if "posix" in item.keywords and os.name != "posix":
            item.add_marker(outside_posix)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolates each test from the environment of whoever runs the suite (autouse).

    `DARK_FACTORY_HOME` and `HOME` point to `tmp_path/home` (factory registry, admin token, and the user's
    .claude/.cursor that connect and the migration write to) and `DARK_FACTORY_AGENT` is removed: the suite passes
    even when run inside an agent's session, and never touches the real home folder.
    """
    folder = tmp_path / "home"
    monkeypatch.setenv("DARK_FACTORY_HOME", str(folder))
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv(AGENT_VARIABLE, raising=False)
    return folder


@pytest.fixture(scope="session")
def _remote_repo_model(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Created once per session; each test gets its own copy in `remote_repo`."""
    root = tmp_path_factory.mktemp("model")
    remote = root / "remote.git"
    git(root, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = root / "seed"
    git(root, "clone", "-q", str(remote), str(seed))
    (seed / "pyproject.toml").write_text('[project]\nname = "target"\nversion = "0.1.0"\n')
    commit_all(seed, "app.py", "print('hi')\n", "init")
    git(seed, "push", "-q", "origin", "main")
    return remote


@pytest.fixture
def remote_repo(tmp_path: Path, _remote_repo_model: Path) -> Path:
    """Bare "remote" repository, for this test only, with an initial commit (`init`) on main: `pyproject.toml`
    and `app.py`. It is the factories' target repository and where merges land."""
    remote = tmp_path / "remote.git"
    shutil.copytree(_remote_repo_model, remote)
    return remote


@pytest.fixture
def factory(tmp_path: Path, remote_repo: Path) -> FactoryStore:
    """Factory with the default team (Sofia, Diego, Otto), without cloning the target repository."""
    return factory_with_team(tmp_path / "fac", remote_repo)


@pytest.fixture
async def cloned_factory(factory: FactoryStore, remote_repo: Path) -> FactoryStore:
    """The `factory` with the target repository already cloned: ready to create worktrees and integrate tasks."""
    await Worktrees(factory.root).clone(str(remote_repo))
    return factory


@pytest.fixture
async def bench(tmp_path: Path, remote_repo: Path) -> Bench:
    """Tools and the real spec flow, without the orchestrator. See `tests.support.bench`."""
    return await Bench.build(tmp_path, remote_repo)


@pytest.fixture
async def build_scene() -> AsyncIterator[BuildScene]:
    """Builds `Scene`s (orchestrator with scripts); stops every orchestrator at the end of the test.

    Same arguments as `tests.support.orchestration.build`.
    """
    scenes: list[Scene] = []

    def _build(
        store: FactoryStore,
        scripts: Mapping[str, Script] | None = None,
        *,
        default: Script | None = None,
        flow: CreateFlow = null_flow,
    ) -> Scene:
        scene = build(store, scripts or {}, default=default, flow=flow)
        scenes.append(scene)
        return scene

    yield _build
    for scene in scenes:
        await scene.orch.stop()
