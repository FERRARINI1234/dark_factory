"""The isolation boundary and its translation for Claude Code, Cursor, bubblewrap and Seatbelt."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.domain.models import Checks, Factory
from dark_factory.providers.isolation import (
    Boundary,
    IsolationLevel,
    boundary,
    bwrap_arguments,
    checks_command,
    effective_level,
    seatbelt_profile,
)
from dark_factory.quality.checks import checks_env
from dark_factory.store.codec import factory_from_meta, factory_to_meta


@pytest.fixture
def fac(tmp_path: Path) -> Path:
    root = tmp_path / "fac"
    for p in (
        ".git",
        ".runtime",
        "specs",
        "agents",
        "knowledge",
        "repo",
        "worktrees/diego-1/spec-001",
        "worktrees/otto-2",
        "worktrees/integration/spec-001",
    ):
        (root / p).mkdir(parents=True)
    (root / "FACTORY.md").write_text("x")
    return root


def _limits(fac: Path, level: IsolationLevel = IsolationLevel.RULES) -> Boundary:
    return boundary(
        level, fac, fac / "worktrees" / "diego-1", fac.parent / "tmp", ("~/secrets",), home=fac.parent / "home"
    )


def test_denies_the_factory_except_the_agent_folder_and_the_home_secrets(fac: Path) -> None:
    denied = set(_limits(fac).denied)
    home = fac.parent / "home"
    assert {fac / ".git", fac / ".runtime", fac / "specs", fac / "repo", fac / "FACTORY.md"} <= denied
    assert fac / "worktrees" / "otto-2" in denied
    assert fac / "worktrees" / "diego-1" not in denied and fac / "worktrees" not in denied
    assert {home / ".ssh", home / ".aws", home / ".config/gh", home / ".dark_factory"} <= denied
    assert Path("~/secrets").expanduser() in denied


def test_checks_in_a_spec_worktree_do_not_hide_their_own_folder(fac: Path) -> None:
    limits = boundary(IsolationLevel.SANDBOX, fac, fac / "worktrees" / "diego-1" / "spec-001", fac.parent / "tmp")
    assert fac / "worktrees" / "diego-1" not in limits.denied


def test_level_none_denies_nothing(fac: Path) -> None:
    assert _limits(fac, IsolationLevel.NONE).denied == ()


def test_claude_settings_at_rules_level(fac: Path) -> None:
    s = _limits(fac).settings_claude(("sudo",))
    deny = s["permissions"]["deny"]
    assert "Bash(sudo)" in deny and "Bash(sudo:*)" in deny
    assert f"Read(/{fac}/.runtime/**)" in deny and f"Edit(/{fac}/.runtime/**)" in deny
    assert f"Read(/{fac}/.runtime/**)".startswith("Read(//")
    assert "Read(**/.env*)" in deny
    assert s["permissions"]["blockReadsOutsideWorkingDirectories"] is True and "sandbox" not in s


def test_claude_settings_at_sandbox_level_turn_on_the_strict_sandbox(fac: Path) -> None:
    s = _limits(fac, IsolationLevel.SANDBOX).settings_claude(())
    sb = s["sandbox"]
    assert sb["enabled"] is True and sb["allowUnsandboxedCommands"] is False
    writable = [str(fac / "worktrees" / "diego-1"), str(fac.parent / "tmp"), str(fac / "repo")]
    assert sb["filesystem"]["allowWrite"] == writable
    assert str(fac / ".git") in sb["filesystem"]["denyRead"]
    assert str(fac / "repo") not in sb["filesystem"]["denyRead"]  # git in the worktree needs the shared clone
    deny = s["permissions"]["deny"]
    assert f"Read(/{fac}/repo/**)" in deny  # the Read tool and commands naming the path stay out of it
    assert f"Edit(/{fac}/repo/**)" not in deny  # in Claude Code an Edit deny becomes a sandbox write deny
    assert f"Edit(/{fac}/.runtime/**)" in deny


def test_claude_settings_without_isolation_only_have_the_commands(fac: Path) -> None:
    assert _limits(fac, IsolationLevel.NONE).settings_claude(("sudo",)) == {
        "permissions": {"deny": ["Bash(sudo)", "Bash(sudo:*)"]}
    }


def test_cursor_rules(fac: Path) -> None:
    deny = _limits(fac).cursor_rules(("git push",))["permissions"]["deny"]
    assert "Shell(git push)" in deny
    assert f"Read({fac}/specs/**)" in deny and f"Write({fac}/specs/**)" in deny and "Read(**/.env*)" in deny


def test_cursor_stays_at_rules_at_sandbox_level() -> None:
    assert effective_level(IsolationLevel.SANDBOX, "cursor") is IsolationLevel.RULES
    assert effective_level(IsolationLevel.SANDBOX, "claude") is IsolationLevel.SANDBOX
    assert effective_level(IsolationLevel.RULES, "cursor") is IsolationLevel.RULES


def test_bwrap_arguments_hide_the_denied_paths_and_open_the_worktree(fac: Path) -> None:
    home = fac.parent / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".netrc").write_text("x")
    (fac.parent / "tmp").mkdir()
    limits = boundary(IsolationLevel.SANDBOX, fac, fac / "worktrees" / "diego-1", fac.parent / "tmp", home=home)
    args = bwrap_arguments(limits, home=home)
    text = " ".join(args)
    assert args[:5] == ["bwrap", "--ro-bind", "/", "/", "--dev"]
    assert f"--bind {fac / 'worktrees' / 'diego-1'} {fac / 'worktrees' / 'diego-1'}" in text
    assert f"--tmpfs {fac / '.runtime'}" in text and f"--tmpfs {home / '.ssh'}" in text
    assert f"--ro-bind /dev/null {home / '.netrc'}" in text
    assert args[-1] == "--" and args[-3:-1] == ["--chdir", str(fac / "worktrees" / "diego-1")]


def test_seatbelt_profile_denies_writes_outside_and_reads_of_denied_paths(fac: Path) -> None:
    profile = seatbelt_profile(_limits(fac, IsolationLevel.SANDBOX), home=fac.parent / "home")
    assert '(deny file-write* (subpath "/"))' in profile
    assert f'(deny file-read* file-write* (subpath "{fac / ".git"}"))' in profile
    assert "allow file-write*" in profile and str((fac / "worktrees" / "diego-1").resolve()) in profile


def test_checks_command_uses_the_sandbox_only_at_sandbox_level(fac: Path) -> None:
    assert checks_command(_limits(fac), "pytest") == ["sh", "-c", "pytest"]
    wrapped = checks_command(_limits(fac, IsolationLevel.SANDBOX), "pytest")
    assert wrapped[-3:] == ["sh", "-c", "pytest"] and wrapped[0] in ("bwrap", "sandbox-exec")


def test_checks_get_only_the_allowed_environment_plus_what_the_factory_allows() -> None:
    source = {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "GH_TOKEN": "t",
        "AZURE_DEVOPS_EXT_PAT": "p",
        "DF_SLACK_URL": "u",
        "VIRTUAL_ENV": "/tmp/df/.venv",
        "DATABASE_URL": "pg://test",
    }
    assert checks_env(source, ("DATABASE_URL",)) == {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "DATABASE_URL": "pg://test",
    }


def test_checks_environment_round_trips_through_factory_md() -> None:
    checks = Checks(command="pytest", env=("DATABASE_URL",))
    f = Factory(root=Path("/tmp/df"), name="t", target_repo="/tmp/df/target", checks=checks)
    assert factory_from_meta(f.root, factory_to_meta(f)).checks == checks


def test_every_agent_reads_the_integration_and_only_some_write_it(fac: Path) -> None:
    integration = fac / "worktrees" / "integration"
    reader = _limits(fac, IsolationLevel.SANDBOX)
    writer = boundary(
        IsolationLevel.SANDBOX, fac, fac / "worktrees" / "otto-2", fac.parent / "tmp", integration_writable=True
    )
    for limits in (reader, writer):
        assert integration not in limits.denied
        assert limits.settings_claude(())["permissions"]["additionalDirectories"] == [str(integration)]

    reader_settings = reader.settings_claude(())
    assert f"Edit(/{integration}/**)" in reader_settings["permissions"]["deny"]
    assert str(integration) not in reader_settings["sandbox"]["filesystem"]["allowWrite"]
    assert f"Write({integration}/**)" in reader.cursor_rules(())["permissions"]["deny"]

    writer_settings = writer.settings_claude(())
    assert f"Edit(/{integration}/**)" not in writer_settings["permissions"]["deny"]
    assert str(integration) in writer_settings["sandbox"]["filesystem"]["allowWrite"]


def test_the_integration_folder_exists_before_the_first_session(tmp_path: Path) -> None:
    # Claude Code ignores an additional directory that is missing when the session starts
    root = tmp_path / "fresh"
    (root / "worktrees" / "ana-1").mkdir(parents=True)
    limits = boundary(IsolationLevel.RULES, root, root / "worktrees" / "ana-1", tmp_path / "tmp")
    integration = root / "worktrees" / "integration"
    assert integration.is_dir()
    assert limits.settings_claude(())["permissions"]["additionalDirectories"] == [str(integration)]


def test_checks_inside_the_integration_keep_it_writable(fac: Path) -> None:
    limits = boundary(IsolationLevel.SANDBOX, fac, fac / "worktrees" / "integration" / "spec-001", fac.parent / "tmp")
    assert limits.integration is None and limits.read_only == []


def test_antigravity_runs_in_the_system_sandbox_from_the_rules_level() -> None:
    assert effective_level(IsolationLevel.RULES, "antigravity") is IsolationLevel.SANDBOX
    assert effective_level(IsolationLevel.SANDBOX, "antigravity") is IsolationLevel.SANDBOX
    assert effective_level(IsolationLevel.NONE, "antigravity") is IsolationLevel.NONE
    assert effective_level(IsolationLevel.RULES, "claude") is IsolationLevel.RULES


def test_the_sandbox_lets_a_cli_write_its_own_state_under_the_home(fac: Path) -> None:
    home = fac.parent / "home"
    (home / ".gemini").mkdir(parents=True)
    args = bwrap_arguments(_limits(fac, IsolationLevel.SANDBOX), home=home, writable_home=(".gemini", ".missing"))
    gemini = str(home / ".gemini")
    assert args[args.index(gemini) - 1 : args.index(gemini) + 2] == ["--bind", gemini, gemini]
    assert str(home / ".missing") not in args
    profile = seatbelt_profile(_limits(fac, IsolationLevel.SANDBOX), home=home, writable_home=(".gemini",))
    assert f'(allow file-write* (subpath "{home / ".gemini"}"))' in profile
