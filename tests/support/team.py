"""Builders of the default test team.

Every test factory starts with three agents, all with the same `python-developer` role:

- Sofia: Supervisor, manager of everyone and the only one who can hire;
- Diego: developer, reports to Sofia;
- Otto: PR reviewer, reports to Sofia.

`RAFA` is a fourth UUID reserved for tests that need one more person on the team.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from dark_factory.domain.models import Agent, Factory, Provider
from dark_factory.store.factory_store import FactoryStore

SOFIA = "aaaaaaaa-0000-0000-0000-000000000001"
DIEGO = "bbbbbbbb-0000-0000-0000-000000000002"
OTTO = "cccccccc-0000-0000-0000-000000000003"
RAFA = "dddddddd-0000-0000-0000-000000000004"

ROLE_PYTHON = "---\nname: python-developer\ndescription: dev\n---\nWrite tests.\n"


def agent(name: str, uuid: str, manager: str | None = None, **fields: Any) -> Agent:
    """A Claude agent with sensible defaults; `fields` overrides any `Agent` attribute."""
    base = Agent(
        uuid=uuid,
        name=name,
        title="Dev",
        provider=Provider.CLAUDE,
        model="claude-haiku-5-5",
        role="python-developer",
        manager=manager,
    )
    return replace(base, **fields)


def factory_with_team(root: Path, remote_repo: Path) -> FactoryStore:
    """Creates the factory in `root`, pointing at `remote_repo`, with the default team already committed.

    Does not clone the target repository; use the `cloned_factory` fixture for that.
    """
    store = FactoryStore.create(
        Factory(root=root, name="Test", target_repo=str(remote_repo), supervisor=SOFIA, reviewer=OTTO)
    )
    (root / "roles" / "python-developer.md").write_text(ROLE_PYTHON)
    store.save_agent(agent("Sofia", SOFIA, can_hire=True, title="Supervisor"))
    store.save_agent(agent("Diego", DIEGO, SOFIA))
    store.save_agent(agent("Otto", OTTO, SOFIA, title="PR reviewer"))
    store.commit("team")
    return store
