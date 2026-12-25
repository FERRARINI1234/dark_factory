"""Bench: the factory tools and the real spec flow (git, checks, local host), without the orchestrator.

Tests play the agents by calling the tools directly, in sequence and without concurrency:

    s = b.spec("Parser")
    t = b.task(s, "Read YAML")
    answer = await b.run(s, t, "read.py", "read = 1\n")   # Diego does it, Sofia integrates
    await b.f.review_pr(b.otto, s, "approve", "ok")

Use the Bench for spec flow rules (integration, checks, sync, PR). To test who wakes whom and when, use the
orchestrator with scripts (`tests.support.orchestration`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dark_factory.domain.models import Agent
from dark_factory.git_svc.integration import Integration
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.host_svc import choose_host
from dark_factory.mcp_server.tools import FactoryTools, _worktree_name
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.spec_flow import SpecFlow
from dark_factory.store.factory_store import FactoryStore
from tests.support.doubles import InMemoryMail
from tests.support.git import commit_all, external_commit, file_on_main, log_main, work_folder
from tests.support.team import DIEGO, OTTO, SOFIA, factory_with_team


@dataclass
class Bench:
    store: FactoryStore
    remote: Path
    tmp: Path
    worktrees: Worktrees
    integration: Integration
    mail: InMemoryMail
    flow: SpecFlow
    f: FactoryTools
    """The factory MCP tools, called in process."""

    @classmethod
    async def build(cls, tmp: Path, remote: Path) -> Bench:
        store = factory_with_team(tmp / "fac", remote)
        wt = Worktrees(store.root)
        await wt.clone(str(remote))
        integ, mail, events = Integration(wt), InMemoryMail(), EventBus()
        flow = SpecFlow(store, wt, choose_host(store.load_factory()), mail, events, integ)
        return cls(store, remote, tmp, wt, integ, mail, flow, FactoryTools(store, wt, integ, mail, flow, events))

    @property
    def sofia(self) -> Agent:
        return self.store.get_agent(SOFIA)

    @property
    def diego(self) -> Agent:
        return self.store.get_agent(DIEGO)

    @property
    def otto(self) -> Agent:
        return self.store.get_agent(OTTO)

    def spec(self, title: str) -> str:
        """Sofia creates a spec; returns its id."""
        self.f.create_spec(self.sofia, title, "request", "goal", "done")
        return self.store.list_specs()[-1].id

    def task(self, spec_id: str, title: str, assignee: str = "Diego") -> str:
        """Sofia creates a task in the spec; returns its id."""
        self.f.create_task(self.sofia, spec_id, title, "do it", "done", assignee=assignee)
        return self.store.list_tasks(spec_id)[-1].id

    async def start(self, spec_id: str, task_id: str) -> Path:
        """Diego starts the task; returns his worktree."""
        return work_folder(await self.f.start_task(self.diego, spec_id, task_id))

    async def run(self, spec_id: str, task_id: str, file: str, content: str) -> str:
        """Diego starts, commits `file` in his worktree and reports; Sofia integrates. Returns her answer."""
        commit_all(await self.start(spec_id, task_id), file, content)
        await self.f.report_done(self.diego, spec_id, task_id, "done")
        return await self.f.integrate_task(self.sofia, spec_id, task_id)

    def owner_worktree(self, spec_id: str) -> Path:
        """Diego's worktree for the spec, even before he starts the task."""
        return self.worktrees.folder(spec_id, _worktree_name(self.diego))

    def external_commit(self, file: str, content: str = "x = 1\n") -> None:
        """Someone outside the factory commits `file` to the remote main (subject `externo: <file>`)."""
        external_commit(self.remote, self.tmp / f"outside-{file.replace('/', '_')}", file, content)

    def remote_log(self) -> list[str]:
        return log_main(self.remote)

    def remote_file(self, path: str) -> str:
        return file_on_main(self.remote, path)
