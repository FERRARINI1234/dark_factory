"""Skills and commands in integrations/: valid format for both clients, cited tools that exist, and installation."""

from __future__ import annotations

import json
import re
from pathlib import Path

import frontmatter
import pytest
from typer.testing import CliRunner

from dark_factory.admin.connect import (
    MCP_NAME,
    OLD_NAMES,
    TOOLS,
    install_files,
    integrations_folder,
    register_mcp_claude,
    register_mcp_cursor,
)
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, echo

INTEGRATIONS = integrations_folder()
SKILLS = sorted(p for p in (INTEGRATIONS / "skills").iterdir() if p.is_dir())
QUOTED_TOOL = re.compile(r"`((?:admin_|submit_request)\w*)")
QUOTED_COMMAND = re.compile(r"`dark-factory ([a-z-]+(?: [a-z][a-z-]*)?)")


def _texts() -> list[Path]:
    return sorted(INTEGRATIONS.rglob("*.md"))


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_front_matter_is_accepted_by_claude_and_cursor(skill: Path) -> None:
    meta = frontmatter.load(skill / "SKILL.md").metadata
    assert meta["name"] == skill.name
    assert "Use when" in str(meta["description"]) and len(str(meta["description"])) <= 1024


@pytest.mark.parametrize("target", sorted(TOOLS))
def test_both_clients_have_the_same_commands(target: str) -> None:
    folder = INTEGRATIONS / TOOLS[target].commands_folder / "commands"
    names = {p.name for p in folder.glob("*.md")}
    assert names == {p.name for p in (INTEGRATIONS / "claude-code" / "commands").glob("*.md")}
    for cmd in folder.glob("*.md"):
        text = cmd.read_text(encoding="utf-8")
        if target == "claude":
            assert frontmatter.loads(text).metadata["description"]
        else:
            assert not text.startswith("---") and "$ARGUMENTS" not in text


async def test_cited_tools_exist_in_the_admin_mcp(cloned_factory: FactoryStore, build_scene: BuildScene) -> None:
    mcp = create_admin_mcp(build_scene(cloned_factory, default=echo).orch, "t")
    existing = {t.name for t in await mcp.list_tools()}
    cited = {name for file in _texts() for name in QUOTED_TOOL.findall(file.read_text(encoding="utf-8"))}
    assert cited and cited <= existing, cited - existing


def test_cited_cli_commands_exist() -> None:
    cited_items = {c for file in _texts() for c in QUOTED_COMMAND.findall(file.read_text(encoding="utf-8"))}
    for command in cited_items:
        assert CliRunner().invoke(app, [*command.split(), "--help"]).exit_code == 0, command


@pytest.mark.parametrize("target", sorted(TOOLS))
def test_install_copies_skills_and_commands_idempotently(target: str, tmp_path: Path) -> None:
    destination = tmp_path / TOOLS[target].user_folder
    (destination / "commands").mkdir(parents=True)
    (destination / "commands" / "mine.md").write_text("from the user")
    install_files(target, destination)
    installed = install_files(target, destination)
    assert (destination / "skills" / "dark-factory-operate" / "SKILL.md").is_file()
    assert (destination / "commands" / "df-status.md").is_file()
    assert (destination / "commands" / "mine.md").read_text() == "from the user"
    assert (destination / "commands" / "df-start.md").is_file()
    assert len(installed) == len(SKILLS) + 8


@pytest.mark.parametrize("target", sorted(TOOLS))
def test_install_removes_commands_and_skills_with_old_names(target: str, tmp_path: Path) -> None:
    destination = tmp_path / TOOLS[target].user_folder
    for name in OLD_NAMES["commands"]:
        (destination / "commands").mkdir(parents=True, exist_ok=True)
        (destination / "commands" / name).write_text("old")
    for name in OLD_NAMES["skills"]:
        (destination / "skills" / name).mkdir(parents=True)
        (destination / "skills" / name / "SKILL.md").write_text("old")
    (destination / "skills" / "my-skill").mkdir()
    install_files(target, destination)
    assert not any((destination / "commands" / name).exists() for name in OLD_NAMES["commands"])
    assert not any((destination / "skills" / name).exists() for name in OLD_NAMES["skills"])
    assert (destination / "skills" / "my-skill").is_dir()
    assert (destination / "commands" / "df-request.md").is_file()
    assert (destination / "skills" / "dark-factory-setup" / "SKILL.md").is_file()


def test_cursor_mcp_keeps_other_servers(tmp_path: Path) -> None:
    file = tmp_path / "mcp.json"
    file.write_text(json.dumps({"mcpServers": {"context7": {"url": "https://x"}}}))
    register_mcp_cursor(file, "http://127.0.0.1:7800/admin/abc")
    register_mcp_cursor(file, "http://127.0.0.1:7801/admin/abc")
    servers = json.loads(file.read_text())["mcpServers"]
    assert servers == {"context7": {"url": "https://x"}, MCP_NAME: {"url": "http://127.0.0.1:7801/admin/abc"}}
    assert file.stat().st_mode & 0o777 == 0o600


def test_claude_mcp_replaces_earlier_registration() -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> int:
        calls.append(cmd)
        return 0

    assert register_mcp_claude("http://u", run)
    assert calls[0][:3] == ["claude", "mcp", "remove"]
    assert calls[1][-2:] == [MCP_NAME, "http://u"] and "--scope" in calls[1]


def test_cli_connect_cursor_in_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    r = CliRunner().invoke(app, ["connect", "cursor", "--project", str(tmp_path / "proj"), "--port", "7811"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "proj" / ".cursor" / "commands" / "df-request.md").is_file()
    url = json.loads((tmp_path / "me" / ".cursor" / "mcp.json").read_text())["mcpServers"][MCP_NAME]["url"]
    assert url.startswith("http://127.0.0.1:7811/admin/")
    assert CliRunner().invoke(app, ["connect", "vim"]).exit_code == 1
