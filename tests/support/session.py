"""Builders to test provider adapters without the real CLI."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

from dark_factory.providers.base import SessionSpec

SESSION_AGENT = "u1"


def session_spec(folder: Path, *, resume_id: str | None = None, deny_commands: tuple[str, ...] = ()) -> SessionSpec:
    """Session of agent `u1` with cwd in `folder`, runtime in `folder/rt` and only the factory MCP."""
    context = folder / "ctx.md"
    context.write_text("context")
    return SessionSpec(
        agent_uuid=SESSION_AGENT,
        cwd=folder,
        model="m",
        context_md=context,
        dir_runtime=folder / "rt",
        mcp_servers={"dark-factory": {"type": "http", "url": "http://127.0.0.1:1/mcp/tok"}},
        resume_id=resume_id,
        deny_commands=deny_commands,
    )


def fake_cli(folder: Path, lines: list[dict[str, object]], before: str = "") -> str:
    """Executable that prints `lines` as NDJSON and exits: a provider that always answers the same.

    `before`: Python code run before printing (e.g. saving argv, writing to stderr).
    Returns the script path, to pass as the adapter's `binary`.
    """
    script = folder / "fake_cli.py"
    body = before + "\n" + "\n".join(f"print({json.dumps(json.dumps(line))}, flush=True)" for line in lines)
    script.write_text(f"#!{sys.executable}\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)
