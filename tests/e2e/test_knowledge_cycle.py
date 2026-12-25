"""Knowledge lifecycle in a real spec: the empty-knowledge warning on the first request, the rule the agent
saves, the review that checks knowledge and the history note linked to the nodes the spec touched.

Orchestrator, git, local host and spec flow are the production ones; only the LLMs are FakeAdapter scripts.
"""

from __future__ import annotations

from dark_factory.domain.models import Agent, SpecStatus
from dark_factory.knowledge.graph import Knowledge
from dark_factory.knowledge.history import EMPTY_KNOWLEDGE_WARNING
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.git import commit_all, git, work_folder
from tests.support.orchestration import USAGE, BuildScene, real_flow


def _by_entry(orch: Orchestrator, title: str) -> None:
    """What the user does from the CLI or the UI: the request goes through intake to the Supervisor."""
    orch.tools.admin.submit_request(title, f"Request: {title}", "cli")
    orch.intake.deliver_pending()


class Team:
    def __init__(self) -> None:
        self.messages: dict[str, list[str]] = {"Sofia": [], "Otto": []}

    async def sofia(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        self.messages["Sofia"].append(msg)
        f = orch.tools
        if "Request: " in msg:
            f.create_spec(me, "Free shipping", msg, "free shipping above 300", "tests pass")
            f.create_task(me, "SPEC-001", "Compute shipping", "d", "ok", assignee="Diego")
            f.assign_task(me, "Diego", "Do T-01", "SPEC-001", "T-01")
        elif "finished T-01" in msg:
            await f.integrate_task(me, "SPEC-001", "T-01")
        return USAGE

    async def diego(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        f = orch.tools
        if "Do T-01" in msg:
            folder = work_folder(await f.start_task(me, "SPEC-001", "T-01"))
            commit_all(folder, "shipping.py", "LIMIT = 300\n")
            f.knowledge.register(
                me.name,
                "rule",
                "Free shipping",
                "Orders above $300 pay no shipping.",
                sources=["repo:shipping.py#L1", "spec:SPEC-001"],
            )
            await f.report_done(me, "SPEC-001", "T-01", "shipping.py ready")
        return USAGE

    async def otto(self, orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        self.messages["Otto"].append(msg)
        if "Review PR " in msg:
            await orch.tools.review_pr(me, "SPEC-001", "approve", "Ok.")
        return USAGE


async def test_merged_spec_becomes_history_linked_to_the_rule_it_touched(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    store = cloned_factory
    team = Team()
    scene = build_scene(store, {"Sofia": team.sofia, "Diego": team.diego, "Otto": team.otto}, flow=real_flow)
    _by_entry(scene.orch, "free shipping")
    await scene.wait_quiet(deadline=20)

    assert store.get_spec("SPEC-001").status is SpecStatus.ARCHIVED
    assert EMPTY_KNOWLEDGE_WARNING in team.messages["Sofia"][0]
    assert "became a knowledge note" in next(m for m in team.messages["Otto"] if "Review PR " in m)

    graph = Knowledge(store.root).reload()
    history = graph.nodes["history/spec-001"]
    assert history.kind == "spec" and "shipping.py" in history.body and "T-01 Compute shipping" in history.body
    assert [(a.source, a.kind) for a in graph.incoming["history/spec-001"]] == [
        ("business/rules/free-shipping", "changed_in")
    ]
    assert "History in knowledge: `history/spec-001`" in team.messages["Sofia"][-1]
    assert "knowledge: history of SPEC-001 (1 node(s) touched)" in git(store.root, "log", "--format=%s")


async def test_knowledge_already_built_gives_no_bootstrap_warning(
    cloned_factory: FactoryStore, build_scene: BuildScene
) -> None:
    from tests.support.knowledge import note

    note(cloned_factory.root, "business/glossary", "# Glossary", kind="glossary", description="Terms.")
    cloned_factory.commit("knowledge")
    received: list[str] = []

    async def sofia(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        received.append(msg)
        return USAGE

    scene = build_scene(cloned_factory, {"Sofia": sofia}, flow=real_flow)
    scene.orch.tools.admin.submit_request("Just look", "Nothing to do.", "cli")
    scene.orch.intake.deliver_pending()
    await scene.wait_quiet()
    assert "New request" in received[0] and EMPTY_KNOWLEDGE_WARNING not in received[0]
