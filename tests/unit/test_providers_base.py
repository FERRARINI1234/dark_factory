"""What holds for every provider: the environment of the session process."""

from __future__ import annotations

from pathlib import Path

from dark_factory.providers.base import AGENT_VARIABLE, session_env
from tests.support.session import SESSION_AGENT, session_spec


def test_session_environment_marks_the_process_with_the_agent_uuid(tmp_path: Path) -> None:
    """The mark lets the factory find orphan sessions and makes the CLI refuse dangerous commands inside an agent."""
    assert session_env(session_spec(tmp_path))[AGENT_VARIABLE] == SESSION_AGENT
