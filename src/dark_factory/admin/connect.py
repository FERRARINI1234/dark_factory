"""Connects the user's Claude Code or Cursor to the factory: skills, commands and the admin MCP."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

MCP_NAME = "dark-factory-admin"

OLD_NAMES = {
    "commands": (
        "df-demanda.md",
        "df-diagnostico.md",
        "df-equipe.md",
        "df-falar.md",
        "df-iniciar.md",
        "df-pausar.md",
        "df-retomar.md",
    ),
    "skills": (
        "dark-factory-configurar",
        "dark-factory-diagnosticar",
        "dark-factory-equipe",
        "dark-factory-operar",
    ),
}
"""Commands and skills installed by v0.6 and earlier, under their old names. Removed on every install."""


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    user_folder: str  # relative to HOME; also the folder name inside a project (.claude / .cursor)
    commands_folder: str  # inside integrations/


TOOLS = {
    "claude": Tool("Claude Code", ".claude", "claude-code"),
    "cursor": Tool("Cursor", ".cursor", "cursor"),
}


def integrations_folder() -> Path:
    """integrations/ packaged in the wheel or, in a clone of the repository, the one at the root."""
    packaged = Path(str(resources.files("dark_factory"))) / "integrations"
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[3] / "integrations"


def remove_old_names(destination: Path) -> list[Path]:
    """Deletes the commands and skills that older versions installed under their old names."""
    removed: list[Path] = []
    for name in OLD_NAMES["commands"]:
        cmd = destination / "commands" / name
        if cmd.is_file():
            cmd.unlink()
            removed.append(cmd)
    for name in OLD_NAMES["skills"]:
        skill = destination / "skills" / name
        if skill.is_dir():
            shutil.rmtree(skill)
            removed.append(skill)
    return removed


def install_files(target: str, destination: Path, source: Path | None = None) -> list[Path]:
    """Copies the dark-factory-* skills and the df-* commands to <destination>/skills and <destination>/commands,
    removing the ones older versions installed under their old names."""
    source = source or integrations_folder()
    tool = TOOLS[target]
    remove_old_names(destination)
    installed: list[Path] = []
    for skill in sorted((source / "skills").iterdir()):
        if (skill / "SKILL.md").is_file():
            target_skill = destination / "skills" / skill.name
            shutil.rmtree(target_skill, ignore_errors=True)
            shutil.copytree(skill, target_skill)
            installed.append(target_skill)
    cmd_folder = destination / "commands"
    cmd_folder.mkdir(parents=True, exist_ok=True)
    for cmd in sorted((source / tool.commands_folder / "commands").glob("*.md")):
        shutil.copyfile(cmd, cmd_folder / cmd.name)
        installed.append(cmd_folder / cmd.name)
    return installed


def register_mcp_cursor(file: Path, url: str) -> None:
    """Adds the admin MCP to Cursor's mcp.json, keeping the other servers."""
    config = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    config.setdefault("mcpServers", {})[MCP_NAME] = {"url": url}
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    file.chmod(0o600)  # the URL carries the admin token


Executor = Callable[[list[str]], int]


def _run(cmd: list[str]) -> int:
    return subprocess.run(cmd, capture_output=True, text=True, check=False).returncode


def register_mcp_claude(url: str, run: Executor = _run) -> bool:
    """Registers the MCP in Claude Code's user scope (replacing an earlier registration)."""
    run(["claude", "mcp", "remove", "--scope", "user", MCP_NAME])
    return run(["claude", "mcp", "add", "--transport", "http", "--scope", "user", MCP_NAME, url]) == 0
