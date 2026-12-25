from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from dark_factory.admin.overview import Live
from dark_factory.domain.models import Agent
from dark_factory.git_svc.integration import Integration
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens
from dark_factory.mcp_server.tools import FactoryTools, SpecFlowPort
from dark_factory.notify.notifier import Notifier
from dark_factory.orchestrator.brakes import Brakes
from dark_factory.orchestrator.budget import Budget
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.idle import Idleness
from dark_factory.orchestrator.intake import Intake
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.orchestrator.scheduler import Scheduler
from dark_factory.orchestrator.supervisor import SessionSupervisor
from dark_factory.providers.base import ProviderAdapter
from dark_factory.quality.checks import RunningChecks
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.index import Telemetry
from dark_factory.telemetry.timeline import Timeline


@dataclass
class Orchestrator:
    """Composition root of a running factory."""

    store: FactoryStore
    events: EventBus
    telemetry: Telemetry
    tokens: Tokens
    worktrees: Worktrees
    integration: Integration
    mailbox: Mailbox
    brakes: Brakes
    supervisor: SessionSupervisor
    scheduler: Scheduler
    tools: FactoryTools = field(init=False)
    intake: Intake = field(init=False)
    idleness: Idleness = field(init=False)
    notifier: Notifier = field(init=False)
    flow: SpecFlowPort = field(init=False)
    budget: Budget = field(init=False)
    running_checks: RunningChecks = field(init=False)

    @classmethod
    def build(
        cls,
        store: FactoryStore,
        url_mcp: str,
        create_adapter: Callable[[Agent], ProviderAdapter],
        flow: Callable[[Orchestrator], SpecFlowPort],
    ) -> Orchestrator:
        if store.migrate_to_knowledge():
            store.commit("knowledge: move adr/, notes/ and knowledgebase/ into knowledge")
        factory = store.load_factory()
        events = EventBus()
        events.listen(Timeline(store.runtime).write)
        telemetry = Telemetry.load(store.runtime)
        tokens = Tokens()
        worktrees = Worktrees(store.root)
        integration = Integration(worktrees)
        mailbox = Mailbox(store.runtime, exists=store.agent_exists)
        brakes = Brakes(budget_usd=factory.budget_usd)
        idleness = Idleness(store, mailbox, events)
        scheduler_ref: list[Scheduler] = []
        supervisor = SessionSupervisor(
            store,
            create_adapter,
            tokens,
            url_mcp,
            telemetry,
            events,
            lambda u: scheduler_ref[0].on_idle(u),
            mailbox.deliver,
            lambda: brakes.paused or (brakes.budget_usd is not None and telemetry.total_cost >= brakes.budget_usd),
            idleness.label,
        )
        events.listen(supervisor.record_task)
        budget = Budget(store, telemetry, mailbox, events)
        events.listen(budget.listen)
        scheduler = Scheduler(store, mailbox, supervisor, brakes, telemetry, events, budget)
        scheduler_ref.append(scheduler)
        mailbox.on_delivery = scheduler.on_delivery
        orch = cls(store, events, telemetry, tokens, worktrees, integration, mailbox, brakes, supervisor, scheduler)
        orch.intake = Intake(store, mailbox)
        orch.running_checks = RunningChecks()
        events.listen(orch.running_checks.listen)
        orch.idleness = idleness
        orch.budget = budget
        orch.notifier = Notifier(
            store.load_committed_factory,
            events,
            lambda: telemetry.total_cost,
            lambda: {p.uuid: p.name for p in store.list_agents()},
        )
        events.listen(orch.notifier.listen)
        orch.flow = flow(orch)
        orch.tools = FactoryTools(
            store, worktrees, integration, mailbox, orch.flow, events, close_session=supervisor.close
        )
        return orch

    def live(self) -> Live:
        """State that only exists while the factory is running, for the overview."""
        return Live(self.brakes.paused, self.brakes.reason, self.telemetry.total_cost, self.telemetry.snapshot())

    def in_turn(self) -> frozenset[str]:
        """Agents in the middle of a turn right now: they count as active on the board."""
        return frozenset(uuid for uuid, e in self.telemetry.agents.items() if e.turn_since is not None)

    def pause(self, reason: str = "paused by the user") -> None:
        self.brakes.pause(reason)
        self.events.publish("factory", paused=True, reason=reason)

    def resume(self) -> None:
        self.brakes.resume()
        self.events.publish("factory", paused=False)
        self.scheduler.resume_all()

    async def stop(self) -> None:
        self.brakes.pause("stopped")
        await self.supervisor.close_all()
