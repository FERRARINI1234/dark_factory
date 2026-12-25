"""Admin MCP (`/admin/<token>`): the owner manages the factory from outside, through an MCP client."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from dark_factory.admin.factories import token_admin
from dark_factory.admin.mcp_admin import create_admin_mcp
from dark_factory.api.app import with_mcp
from dark_factory.mcp_server.server import create_mcp_server
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, echo
from tests.support.server import call_tool, running_server


@pytest.fixture
async def base_admin(cloned_factory: FactoryStore, build_scene: BuildScene) -> AsyncIterator[str]:
    """`.../admin` URL of the running server; the valid token is the one from `token_admin()`."""
    orch = build_scene(cloned_factory, default=echo).orch
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    async with running_server(asgi) as root:
        yield f"{root}/admin"


async def test_wrong_token_is_refused(base_admin: str) -> None:
    error, text = await call_tool(f"{base_admin}/wrong", "admin_list_agents")
    assert error and "Invalid" in text


async def test_admin_hires_an_agent_who_then_shows_in_the_list(base_admin: str) -> None:
    url = f"{base_admin}/{token_admin()}"
    error, text = await call_tool(
        url,
        "admin_hire_agent",
        name="Lia",
        title="QA",
        provider="claude",
        model="claude-haiku-5-5",
        role="python-developer",
        manager="Sofia",
    )
    assert not error, text
    _, text = await call_tool(url, "admin_list_agents")
    assert "Lia" in text


async def test_admin_sets_a_copy_of_the_role_on_the_agent(base_admin: str) -> None:
    url = f"{base_admin}/{token_admin()}"
    await call_tool(
        url,
        "admin_hire_agent",
        name="Lia",
        title="QA",
        provider="claude",
        model="claude-haiku-5-5",
        role="python-developer",
        manager="Sofia",
    )
    error, text = await call_tool(url, "admin_set_role", agent="Lia", role="python-developer", duplicate=True)
    assert not error and "python-developer-lia" in text


async def test_admin_submits_a_request_delivered_to_the_supervisor(base_admin: str) -> None:
    error, text = await call_tool(f"{base_admin}/{token_admin()}", "submit_request", title="Parser", text="read YAML")
    assert not error and "delivered" in text


async def test_admin_request_with_an_unknown_priority_is_refused(base_admin: str) -> None:
    url = f"{base_admin}/{token_admin()}"
    _, text = await call_tool(url, "submit_request", title="Parser", text="read YAML", priority="urgent")
    assert "unknown priority 'urgent'" in text
