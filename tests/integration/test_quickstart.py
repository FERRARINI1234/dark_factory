"""First run: `quickstart` detects the checks from the language, asks the minimum and creates the factory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin.quickstart import system_language
from dark_factory.admin.team_templates import load_team_template
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.projects import target_repo, without_provider_clis


@pytest.fixture(autouse=True)
def no_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    without_provider_clis(monkeypatch, home)


def _repo(tmp_path: Path, file: str) -> Path:
    return target_repo(tmp_path / f"target-{file.replace('.', '-')}", file)


@pytest.mark.parametrize(
    ("file", "checks"),
    [
        ("pyproject.toml", "uv run pytest -q"),
        ("package.json", "npm test"),
        ("go.mod", "go test ./..."),
        ("Cargo.toml", "cargo test"),
    ],
)
def test_interactive_detects_the_checks_of_each_language(tmp_path: Path, file: str, checks: str) -> None:
    repo = _repo(tmp_path, file)
    folder = tmp_path / "fac"
    # repo, name, folder, team, checks (accept the detected one), budget, isolation, language, connect,
    # sample request
    entries = f"{repo}\nAlfa\n{folder}\nbugfix\n\n15\nrules\npt-BR\nnone\ny\n"

    r = CliRunner().invoke(app, ["quickstart"], input=entries)

    assert r.exit_code == 0, r.output
    assert f"[{checks}]" in r.output
    f = FactoryStore(folder).load_factory()
    assert f.name == "Alfa" and f.checks is not None and f.checks.command == checks
    assert f.budget_usd == 15 and f.isolation == "rules" and f.language == "pt-BR"
    assert {p.name for p in FactoryStore(folder).list_agents()} >= {"Supervisor", "Reviewer"}
    assert len(FactoryStore(folder).list_agents()) == len(load_team_template("bugfix").agents)
    assert len(FactoryStore(folder).pending_requests()) == 1


def test_non_interactive_with_yes_uses_the_defaults(tmp_path: Path, home: Path) -> None:
    repo = _repo(tmp_path, "pyproject.toml")
    r = CliRunner().invoke(app, ["quickstart", "--repo", str(repo), "--yes", "--no-sample-request"])

    assert r.exit_code == 0, r.output
    folder = home / "factories" / "target-pyproject-toml"
    f = FactoryStore(folder).load_factory()
    assert f.checks is not None and f.checks.command == "uv run pytest -q"
    assert f.budget_usd == 20 and f.isolation == "rules"
    assert not FactoryStore(folder).pending_requests()
    assert f"dark-factory serve -f {folder}" in r.output


def test_detect_as_json_creates_nothing(tmp_path: Path, home: Path) -> None:
    repo = _repo(tmp_path, "package.json")
    r = CliRunner().invoke(app, ["quickstart", "--detect", "--json", "--repo", str(repo)])

    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["checks"] == ["npm test", "pnpm test"]
    assert data["clis"] == {"claude": None, "cursor": None, "opencode": None, "antigravity": None, "gh": None}
    assert {m["name"] for m in data["team_templates"]} == {"feature", "bugfix", "refactor"}
    assert data["defaults"]["connect"] == "none" and data["defaults"]["checks"] == "npm test"
    assert set(data) >= {"llm_models", "isolation_levels", "sandbox", "factories"}
    assert not (home / "factories").exists()


def test_invalid_connect_is_refused_before_creating(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "go.mod")
    r = CliRunner().invoke(app, ["quickstart", "--repo", str(repo), "--yes", "--connect", "vim"])
    assert r.exit_code == 1 and "claude, cursor" in r.output


@pytest.mark.parametrize(
    ("env", "code"), [("pt_BR.UTF-8", "pt-BR"), ("en_US.UTF-8", "en"), ("C", "en"), ("", "en"), ("es", "es")]
)
def test_language_comes_from_the_system_locale(monkeypatch: pytest.MonkeyPatch, env: str, code: str) -> None:
    for var in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", env)
    assert system_language() == code
