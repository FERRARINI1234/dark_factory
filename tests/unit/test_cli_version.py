"""`doctor` warns when a provider CLI version is outside the validated range."""

from __future__ import annotations

import pytest

from dark_factory.cli import version_notice


@pytest.mark.parametrize(
    ("cli", "version"),
    [
        ("claude", "2.1.357 (Claude Code)"),
        ("cursor (agent)", "2026.12.15-99da7c2"),
        ("gh", "gh version 2.4.0"),
    ],
)
def test_validated_version_or_unknown_cli_gives_no_notice(cli: str, version: str) -> None:
    assert version_notice(cli, version) is None


def test_claude_outside_the_validated_range_gives_a_notice() -> None:
    assert "validated with 2.1.x" in (version_notice("claude", "2.3.0 (Claude Code)") or "")


def test_version_checked_on_the_machine_beats_the_one_in_the_code() -> None:
    from dark_factory.domain.models import Provider
    from dark_factory.providers.contract import Check, write_validated

    write_validated(Check(Provider.CLAUDE, "2.3.1"))
    assert version_notice("claude", "2.3.9 (Claude Code)") is None
    notice = version_notice("claude", "2.1.357 (Claude Code)") or ""
    assert "validated with 2.3.x (on this machine)" in notice and "check-providers" in notice
