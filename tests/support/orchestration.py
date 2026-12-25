"""The real orchestrator with agents scripted through the `FakeAdapter`, without any LLM.

A script is an `async (orch, me, message) -> events` function that runs on each of the agent's turns. It can
call the factory tools (`orch.tools`) as an agent would and returns the turn's events.

    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        if "Do T-01" in msg:
            ...  # start_task, commit, report_done
        return USAGE

    scene = build_scene(cloned_factory, {"Sofia": sofia, "Diego": diego})   # conftest fixtures
    request(scene.orch, "Request: parser")
    await scene.wait_quiet()

The `FakeAdapter` turns a script exception into an `error` event, which the test would only notice by timing out.
The `Scene` keeps those exceptions and re-raises them while waiting, with the original cause.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from dark_factory.domain.models import Agent, Message, MessageKind
from dark_factory.host_svc import choose_host
from dark_factory.mcp_server.tools import SpecFlowPort
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.orchestrator.spec_flow import SpecFlow
from dark_factory.providers.base import AdapterEvent, SessionSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore, NotFound, now
from tests.support.doubles import NullFlow
from tests.support.team import SOFIA

Script = Callable[[Orchestrator, Agent, str], Awaitable[list[AdapterEvent]]]
CreateFlow = Callable[[Orchestrator], SpecFlowPort]

FAKE_MCP_URL = "http://127.0.0.1:1/mcp"
"""Scripted agents call the tools in process; the HTTP MCP is never used."""

USAGE = [AdapterEvent("usage", tokens_in=10, tokens_out=5, context=1000)]
"""Events of a cheap turn with little context."""

DEADLINE_S = 10.0


async def silent(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
    """Script that ends the turn without doing anything."""
    return []


async def answers_ok(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
    """Script that only answers "ok" in the chat."""
    return [AdapterEvent("text", {"text": "ok"})]


async def echo(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
    """Script that answers "<name> received" in the chat."""
    return [AdapterEvent("text", {"text": f"{me.name} received"})]


def null_flow(orch: Orchestrator) -> SpecFlowPort:
    """No PR and no merge: to test the orchestrator without the spec cycle."""
    return NullFlow()


def real_flow(orch: Orchestrator) -> SpecFlowPort:
    """The production `SpecFlow`, with the host chosen by the factory (local, in tests)."""
    return SpecFlow(
        orch.store,
        orch.worktrees,
        choose_host(orch.store.load_factory()),
        orch.mailbox,
        orch.events,
        orch.integration,
    )


class ScriptFailed(AssertionError):
    """A script raised an exception during the turn; the cause is in `__cause__`."""


@dataclass
class Scene:
    """An orchestrator built with scripts, and what happened to its sessions."""

    orch: Orchestrator
    sessions: dict[str, list[FakeAdapter]] = field(default_factory=dict)
    """Adapters created per agent name, in order; a renewed or resumed agent gets a new one."""
    errors: list[Exception] = field(default_factory=list)

    def specification(self, name: str) -> SessionSpec:
        """The `SessionSpec` the most recent session of `name` was opened with (cwd, MCPs, denied commands...)."""
        spec = self.sessions[name][-1]._spec
        assert spec is not None, f"the session of {name} was not started"
        return spec

    def check_scripts(self) -> None:
        if self.errors:
            raise ScriptFailed(f"a script failed: {self.errors[0]!r}") from self.errors[0]

    async def wait_idle(self, deadline: float = DEADLINE_S) -> None:
        """Wait for the scheduler and every session to stop, even with messages still in an inbox.

        Use it when nothing should wake up (factory paused, agent stuck) to assert what did not happen.
        """
        await _stable(self, lambda: not self.orch.scheduler.in_progress, deadline)

    async def wait_quiet(self, deadline: float = DEADLINE_S) -> None:
        """Wait for the scheduler and sessions to stop and every inbox to empty."""

        def quiet() -> bool:
            pending = any(self.orch.mailbox.pending_ones(p.uuid) for p in self.orch.store.list_agents())
            return not (self.orch.scheduler.in_progress or pending)

        await _stable(self, quiet, deadline)

    async def until(self, condition: Callable[[], bool], deadline: float = 15.0) -> None:
        """Wait for `condition()` to become true; `NotFound` counts as "not yet"."""
        end = time.monotonic() + deadline
        while not _evaluate(condition):
            self.check_scripts()
            if time.monotonic() > end:
                raise TimeoutError("the condition was not met in time")
            await asyncio.sleep(0.02)
        self.check_scripts()


async def _stable(scene: Scene, condition: Callable[[], bool], deadline: float) -> None:
    """`condition` true for 5 checks in a row (about 100 ms).

    The window covers what the scheduler cannot see yet: resumes scheduled with `call_later` (tests use 10 ms
    delays) and answers to turns that have just ended.
    """
    end = asyncio.get_running_loop().time() + deadline
    stable = 0
    while stable < 5:
        scene.check_scripts()
        if asyncio.get_running_loop().time() > end:
            raise TimeoutError("the orchestrator did not settle in time")
        stable = stable + 1 if condition() else 0
        await asyncio.sleep(0.02)
    scene.check_scripts()


def _evaluate(condition: Callable[[], bool]) -> bool:
    try:
        return condition()
    except NotFound:
        return False


def build(
    store: FactoryStore,
    scripts: Mapping[str, Script],
    *,
    default: Script | None = None,
    flow: CreateFlow = null_flow,
) -> Scene:
    """Build the production orchestrator with one `FakeAdapter` per session, driven by `scripts[name]`.

    An agent without a script uses `default`; without `default`, waking it is a test error (ends up in
    `Scene.errors`). Prefer the `build_scene` fixture, which closes the orchestrators at the end of the test.
    """
    scene: Scene

    def create(agent: Agent) -> FakeAdapter:
        async def script(spec: SessionSpec, msg: str) -> list[AdapterEvent]:
            chosen = scripts.get(agent.name, default)
            try:
                if chosen is None:
                    raise KeyError(f"{agent.name} woke up, but the test gave them no script")
                return await chosen(scene.orch, agent, msg)
            except Exception as exc:
                scene.errors.append(exc)
                raise

        adapter = FakeAdapter(script)
        scene.sessions.setdefault(agent.name, []).append(adapter)
        return adapter

    scene = Scene(Orchestrator.build(store, FAKE_MCP_URL, create, flow))
    return scene


class BuildScene(Protocol):
    """Signature of the `build_scene` fixture (the same as `build`)."""

    def __call__(
        self,
        store: FactoryStore,
        scripts: Mapping[str, Script] | None = None,
        *,
        default: Script | None = None,
        flow: CreateFlow = null_flow,
    ) -> Scene: ...


def request(orch: Orchestrator, text: str) -> None:
    """The user hands a request to the Supervisor (Sofia)."""
    message_to(orch, SOFIA, text, kind=MessageKind.SYSTEM)


def message_to(
    orch: Orchestrator,
    destination: str,
    text: str,
    *,
    sender: str = "owner",
    kind: MessageKind = MessageKind.MESSAGE,
    spec: str | None = None,
) -> None:
    """Deliver a message to the inbox of `destination`; the scheduler wakes the agent."""
    orch.mailbox.deliver(
        Message(
            id=str(uuid.uuid4()),
            sender=sender,
            recipient=destination,
            kind=kind,
            text=text,
            created_at=now(),
            spec=spec,
        )
    )
