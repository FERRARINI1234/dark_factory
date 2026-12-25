"""Team templates: each one builds a valid factory, with hierarchy, slots and resolved roles."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin.service import InvalidManagement
from dark_factory.admin.team_templates import apply_team, list_teams, load_team_template
from dark_factory.catalog.roles import Catalog
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.team import OTTO, SOFIA


def _cli(*args: str) -> str:
    r = CliRunner().invoke(app, list(args))
    assert r.exit_code == 0, r.output
    return r.output


@pytest.fixture
def no_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)


@pytest.mark.parametrize("team", ["feature", "bugfix", "refactor"])
def test_factory_created_from_the_template_has_a_valid_team_and_doctor_is_clean(
    team: str, tmp_path: Path, remote_repo: Path, no_clis: None
) -> None:
    folder = tmp_path / team
    _cli("factory", "new", str(folder), "--name", team.title(), "--repo", str(remote_repo), "--team", team)
    store = FactoryStore(folder)
    f = store.load_factory()
    agents = {p.uuid: p for p in store.list_agents()}
    expected = load_team_template(team)

    assert len(agents) == len(expected.agents)
    assert f.supervisor in agents and agents[f.supervisor].manager is None
    assert f.reviewer in agents and agents[f.reviewer].manager == f.supervisor
    assert (f.qa in agents) == any(p.get("role") == "qa" for p in expected.agents)
    assert all(p.manager in agents for p in agents.values() if p.uuid != f.supervisor)
    catalog = Catalog(f)
    for p in agents.values():
        catalog.resolver(p.role)
    assert f.max_parallel == expected.factory["max_parallel"]
    doctor = CliRunner().invoke(app, ["doctor"]).output
    assert f"✓ {team.title()}: ok" in doctor and f"✗ {team.title()}" not in doctor


def test_applying_to_an_existing_factory_keeps_the_filled_slots(cloned_factory: FactoryStore) -> None:
    before = {p.uuid for p in cloned_factory.list_agents()}
    hired = apply_team(cloned_factory, "feature")

    f = cloned_factory.load_factory()
    assert (f.supervisor, f.reviewer) == (SOFIA, OTTO)
    assert {p.title for p in hired} == {"Developer", "QA", "Librarian"} and len(hired) == 4
    assert all(p.manager == SOFIA for p in hired)
    assert f.qa == next(p.uuid for p in hired if p.title == "QA")
    assert before < {p.uuid for p in cloned_factory.list_agents()}


def test_missing_template_and_listing(tmp_path: Path) -> None:
    with pytest.raises(InvalidManagement, match="does not exist"):
        load_team_template("marketing")
    assert [m.name for m in list_teams()] == ["bugfix", "feature", "refactor"]
    assert "Librarian" in _cli("factory", "teams")
