"""Agent MCP (`/mcp/<token>`): the same HTTP server Claude and Cursor use, speaking real MCP."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest

from dark_factory.domain.models import TaskStatus
from dark_factory.git_svc.integration import Integration
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens, app_mcp, create_mcp_server
from dark_factory.mcp_server.tools import FactoryTools
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore
from tests.support.doubles import InMemoryMail, NullFlow
from tests.support.git import commit_all, work_folder
from tests.support.server import call_tool as _call
from tests.support.server import running_server
from tests.support.team import DIEGO, SOFIA


@dataclass
class Environment:
    """Running MCP server over a cloned factory, with in-memory mail and no PR flow."""

    url: str
    tokens: Tokens
    store: FactoryStore
    worktrees: Worktrees
    mail: InMemoryMail


@pytest.fixture
async def env(cloned_factory: FactoryStore) -> AsyncIterator[Environment]:
    store = cloned_factory
    wt = Worktrees(store.root)
    mail = InMemoryMail()
    tools = FactoryTools(store, wt, Integration(wt), mail, NullFlow(), EventBus())
    tokens = Tokens()
    _, app = app_mcp(create_mcp_server(tools, tokens))
    async with running_server(app) as base:
        yield Environment(f"{base}/mcp", tokens, store, wt, mail)


def _url(env: Environment, agent: str) -> str:
    """MCP URL with a token issued for `agent`, as the supervisor does when it opens the session."""
    return f"{env.url}/{env.tokens.emit(agent)}"


async def test_unknown_token_is_refused(env: Environment) -> None:
    error, text = await _call(f"{env.url}/missing", "get_my_team")
    assert error and "Unknown or closed session" in text


async def test_supervisor_sees_the_whole_team(env: Environment) -> None:
    error, text = await _call(_url(env, SOFIA), "get_my_team")
    assert not error and "Diego" in text and "Otto" in text


async def test_only_the_supervisor_creates_specs(env: Environment) -> None:
    error, text = await _call(_url(env, DIEGO), "create_spec", title="x", request="d", goal="o", definition_of_done="p")
    assert error and "Only the Supervisor" in text


async def test_cycle_from_spec_to_integrated_task_through_the_mcp(env: Environment) -> None:
    """Sofia creates a spec and a task; Diego starts, commits and reports; only Sofia, the reviewer, can integrate."""
    sofia, diego = _url(env, SOFIA), _url(env, DIEGO)

    error, _ = await _call(sofia, "create_spec", title="Parser", request="d", goal="o", definition_of_done="p")
    assert not error
    error, text = await _call(
        sofia,
        "create_task",
        spec_id="SPEC-001",
        title="Read YAML",
        description="d",
        definition_of_done="tests",
        assignee="Diego",
    )
    assert not error, text

    error, text = await _call(diego, "start_task", spec_id="SPEC-001", task_id="T-01")
    assert not error, text
    commit_all(work_folder(text), "parser.py", "def read():\n    return {}\n")

    error, _ = await _call(diego, "report_done", spec_id="SPEC-001", task_id="T-01", summary="done")
    assert not error
    assert env.mail.messages[-1].recipient == SOFIA

    error, text = await _call(diego, "integrate_task", spec_id="SPEC-001", task_id="T-01")
    assert error and "is not awaiting your review" in text

    error, text = await _call(sofia, "integrate_task", spec_id="SPEC-001", task_id="T-01")
    assert not error, text
    task = env.store.get_task("SPEC-001", "T-01")
    assert task.status is TaskStatus.DONE and task.commit
    owner_tasks = next((env.store.root / "agents").glob(f"{DIEGO}-*")) / "TASKS.md"
    assert "SPEC-001 T-01 Read YAML" in owner_tasks.read_text()


async def test_general_learning_goes_to_memory_and_to_the_knowledge_base(env: Environment) -> None:
    error, text = await _call(_url(env, DIEGO), "save_learning", text="The repo uses uv.", general=True)
    assert not error and "knowledge base" in text
    assert any("The repo uses uv." in a.read_text() for a in (env.store.root / "knowledge" / "notes").glob("*.md"))
    assert "The repo uses uv." in env.store.read_memory(DIEGO)


async def test_only_agents_allowed_to_hire_can_hire_and_the_hire_reports_to_them(env: Environment) -> None:
    sofia, diego = _url(env, SOFIA), _url(env, DIEGO)
    args = {
        "name": "Bruno",
        "title": "QA",
        "provider": "claude",
        "model": "claude-haiku-5-5",
        "role": "python-developer",
    }
    error, text = await _call(diego, "hire_agent", **args)
    assert error and "permission" in text
    error, text = await _call(sofia, "hire_agent", **args)
    assert not error, text
    bruno = next(p for p in env.store.list_agents() if p.name == "Bruno")
    assert bruno.manager == SOFIA and bruno.created_by == SOFIA
