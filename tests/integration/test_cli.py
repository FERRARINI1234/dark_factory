"""The `dark-factory` CLI end to end through Typer, against real factories in `tmp_path`.

The autouse `home` fixture isolates DARK_FACTORY_HOME, so `init` and `factory new` never touch the machine.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from dark_factory.cli import app
from dark_factory.providers.base import AGENT_VARIABLE
from dark_factory.store.factory_store import FactoryStore


def _cli(*args: str) -> Result:
    return CliRunner().invoke(app, list(args))


def _ok(*args: str) -> str:
    """Runs the command, requires exit code 0 and returns the output."""
    r = _cli(*args)
    assert r.exit_code == 0, r.output
    return r.output


def _new_factory(folder: Path, name: str, repo: Path, *extra: str) -> str:
    return _ok("factory", "new", str(folder), "--name", name, "--repo", str(repo), *extra)


@pytest.fixture
def without_machine_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    """`doctor` finds neither claude, cursor nor gh: the result does not depend on what is installed."""
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)


@pytest.fixture
def alfa(tmp_path: Path, remote_repo: Path, without_machine_clis: None) -> FactoryStore:
    """`init` followed by `factory new` of the "Alfa" factory, which becomes the default factory of the commands."""
    _ok("init")
    _new_factory(tmp_path / "fac", "Alfa", remote_repo)
    return FactoryStore((tmp_path / "fac").resolve())


def test_init_writes_the_admin_token_readable_only_by_the_owner(home: Path) -> None:
    _ok("init")
    assert (home / "admin.token").stat().st_mode & 0o777 == 0o600


def test_factory_new_clones_the_target_repo_and_registers_the_factory(tmp_path: Path, remote_repo: Path) -> None:
    output = _new_factory(tmp_path / "fac", "Alfa", remote_repo)
    assert "created" in output and (tmp_path / "fac" / "repo" / "HEAD").exists()
    assert "Alfa" in _ok("factory", "list")


def test_new_factory_already_has_a_supervisor_and_a_reviewer(alfa: FactoryStore) -> None:
    agents = _ok("agent", "list")
    assert "Supervisor" in agents and "Reviewer" in agents


def test_agent_hire_and_edit_save_manager_skills_and_context_window(alfa: FactoryStore) -> None:
    _ok(
        "agent",
        "hire",
        "Diego",
        "--title",
        "Data Engineer",
        "--role",
        "supervisor",
        "--manager",
        "Supervisor",
        "--skill",
        "python",
        "--mcp",
        "context7",
    )
    _ok("agent", "edit", "Diego", "--context", "80000")
    diego = next(p for p in alfa.list_agents() if p.name == "Diego")
    assert diego.context_window_max == 80000 and diego.skills == ("python",)


def test_disabled_agent_shows_as_inactive(alfa: FactoryStore) -> None:
    _ok("agent", "hire", "Diego", "--title", "Dev", "--role", "supervisor")
    _ok("agent", "disable", "Diego")
    assert "INACTIVE" in _ok("agent", "list")


def test_agent_with_unknown_role_fails(alfa: FactoryStore) -> None:
    assert _cli("agent", "hire", "X", "--title", "Y", "--role", "missing").exit_code == 1


def test_role_list_and_show_display_the_factory_roles(alfa: FactoryStore) -> None:
    assert "supervisor" in _ok("role", "list")
    assert "# Supervisor" in _ok("role", "show", "supervisor")


def test_request_from_the_cli_stays_pending_with_source_cli(alfa: FactoryStore) -> None:
    assert "submitted" in _ok("request", "Export trace", "--text", "as JSON")
    assert alfa.pending_requests()[0].source == "cli"


def test_request_with_an_unknown_priority_is_refused(alfa: FactoryStore) -> None:
    assert _cli("request", "Export trace", "--priority", "urgent").exit_code != 0
    assert alfa.pending_requests() == []
    assert "submitted" in _ok("request", "Export trace", "--priority", "high")
    assert alfa.pending_requests()[0].priority == "high"


def test_admin_token_shows_the_admin_mcp_setup(alfa: FactoryStore) -> None:
    assert "dark-factory-admin" in _ok("admin-token")


def test_doctor_says_ok_for_a_factory_with_clone_supervisor_and_reviewer(alfa: FactoryStore) -> None:
    assert "Alfa: ok" in _cli("doctor").output


def test_doctor_warns_about_a_factory_without_checks(alfa: FactoryStore) -> None:
    output = _cli("doctor").output
    assert "Alfa: no checks" in output and "uncommitted" not in output


def test_doctor_warns_about_factory_md_edited_without_commit(alfa: FactoryStore) -> None:
    with (alfa.root / "FACTORY.md").open("a") as f:
        f.write("\nmanual change\n")
    assert "Alfa: FACTORY.md has uncommitted changes" in _cli("doctor").output


def test_doctor_does_not_warn_about_checks_for_a_factory_created_with_checks(
    tmp_path: Path, remote_repo: Path, without_machine_clis: None
) -> None:
    _new_factory(tmp_path / "beta", "Beta", remote_repo, "--checks", "uv run pytest -q")
    assert "Beta: no checks" not in _cli("doctor").output


@pytest.mark.parametrize("command", [["serve"], ["init"], ["factory", "new", "x", "--name", "a", "--repo", "b"]])
def test_inside_an_agent_the_cli_refuses_to_start_or_create_a_factory(
    command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent with a shell cannot start another factory or touch the owner's registry."""
    monkeypatch.setenv(AGENT_VARIABLE, "u1")
    r = _cli(*command)
    assert r.exit_code == 2 and "inside an agent session" in r.output


def test_inside_an_agent_the_cli_still_lists_factories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(AGENT_VARIABLE, "u1")
    assert _cli("factory", "list").exit_code == 0


def test_knowledge_search_show_and_path_from_the_terminal(alfa: FactoryStore) -> None:
    from tests.support.knowledge import note

    note(alfa.root, "business/entities/order", "# Order", kind="entity", description="A sale.")
    note(
        alfa.root,
        "business/rules/shipping",
        "# Shipping\n\n## Relations\n- applies_to [[order]]",
        kind="rule",
        description="Free shipping above 300.",
    )
    assert "business/rules/shipping" in _ok("knowledge", "search", "free shipping")
    assert "`business/rules/shipping` applies_to →" in _ok("knowledge", "show", "order")
    assert "applies_to" in _ok("knowledge", "path", "shipping", "order")
    r = _cli("knowledge", "show", "ghost")
    assert r.exit_code == 1 and "is not in knowledge" in r.output


def test_knowledge_lint_exits_with_error_on_a_broken_link(alfa: FactoryStore) -> None:
    from tests.support.knowledge import note

    _ok("knowledge", "lint")
    note(alfa.root, "patterns/names", "# Names\n\n## Relations\n- uses [[missing]]", kind="pattern", description="d")
    r = _cli("knowledge", "lint")
    assert r.exit_code == 1 and "broken link uses [[missing]]" in r.output
