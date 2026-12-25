"""Factory overview as text: what is happening right now, for the admin MCP and the CLI."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from dark_factory.domain.models import Spec, SpecStatus, TaskStatus
from dark_factory.orchestrator.idle import has_open_task
from dark_factory.orchestrator.session_state import SessionStates
from dark_factory.providers.isolation import IsolationLevel, effective_level
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.timeline import timeline_text

CLOSED = {SpecStatus.MERGED}


@dataclass(frozen=True, slots=True)
class Live:
    """What only the serve knows. When it is not running, the overview comes from the files alone."""

    paused: bool = False
    reason: str | None = None
    total_cost_usd: float = 0.0
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)


def overview(store: FactoryStore, live: Live | None = None, all_specs: bool = False) -> str:
    f = store.load_factory()
    lines = [f"# {f.name}", f"Target repository: {f.target_repo} (base {f.base_branch})"]
    if live is None:
        lines.append("Situation: not running (start it with `dark-factory serve`)")
    else:
        situation = f"paused ({live.reason})" if live.paused else "running"
        limit_usd = f" of US$ {f.budget_usd:.2f} (budget)" if f.budget_usd else " · no budget"
        lines.append(f"Situation: {situation} · spent US$ {live.total_cost_usd:.2f}{limit_usd}")

    specs = store.list_specs()
    doing: dict[str, str] = {}
    for s in specs:
        for t in store.list_tasks(s.id):
            if t.status is TaskStatus.DOING and t.assignee:
                doing[t.assignee] = f"{s.id}/{t.id} {t.title}"

    stuck_items = SessionStates(store.runtime).stuck_items()
    level = IsolationLevel(store.load_committed_factory().isolation)
    lines.append("\n## Team")
    names = {p.uuid: p.name for p in store.list_agents()}
    for p in store.list_agents():
        if not p.active:
            continue
        state = (live.agents.get(p.uuid, {}) if live else {}).get("status") or "idle"
        if state == "idle" and not has_open_task(store, p.uuid):
            state = "awaiting orders"
        state = state.replace("_", " ")
        if p.uuid in stuck_items:
            state = f"STUCK: {stuck_items[p.uuid] or 'no response'}"
        manager = f" · manager {names.get(p.manager, '—')}" if p.manager else ""
        lines.append(
            f"- {p.name} ({p.title}{manager}) · {p.provider.value}/{p.model} · {state}"
            f" · {doing.get(p.uuid, 'no task')} · isolation {effective_level(level, p.provider.value).value}"
        )

    visible = [s for s in specs if all_specs or s.status not in CLOSED]
    lines.append("\n## " + ("Specs" if all_specs else "Open specs"))
    if not visible:
        lines.append("- none")
    for s in visible:
        lines.append(_spec_line(store, s))
    pending_ones = store.pending_requests()
    if pending_ones:
        lines.append(
            f"\n{len(pending_ones)} request(s) waiting for the Supervisor: " + ", ".join(d.title for d in pending_ones)
        )
    return "\n".join(lines)


def _spec_line(store: FactoryStore, s: Spec) -> str:
    count = Counter(t.status.value for t in store.list_tasks(s.id))
    tasks = " ".join(f"{st} {count[st]}" for st in ("todo", "doing", "blocked", "done") if count[st])
    pr = f" · PR {s.pr.status}" + (f" {s.pr.url}" if s.pr.url else "") if s.pr.status else ""
    budget = " · BLOCKED BY THE BUDGET (dark-factory spec raise-budget)" if s.budget_blocked else ""
    return f"- {s.id} {s.title} · {s.status.value} · {tasks or 'no tasks'}{pr}{budget}"


def spec_detail(store: FactoryStore, spec_id: str) -> str:
    s = store.get_spec(spec_id)
    names = {p.uuid: p.name for p in store.list_agents()}
    lines = [_spec_line(store, s).removeprefix("- "), ""]
    for t in store.list_tasks(s.id):
        extra = f" · blocker: {t.blocker}" if t.blocker else ""
        extra += " · awaiting review" if t.awaiting_review else ""
        extra += f" · commit {t.commit[:8]}" if t.commit else ""
        lines.append(f"- {t.id} [{t.status.value}] {t.title} · {names.get(t.assignee or '', '—')}{extra}")
    return "\n".join(lines)


def timeline(store: FactoryStore, spec_id: str) -> str:
    store.get_spec(spec_id)
    names = {p.uuid: p.name for p in store.list_agents()}
    return f"## Timeline of {spec_id}\n" + timeline_text(store.runtime, spec_id, names)
