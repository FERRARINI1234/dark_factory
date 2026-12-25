"""Each spec's timeline: the flow events with a `spec`, written to `.runtime/timeline/<SPEC>.jsonl`."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.git_svc.integration import CommitInfo
from dark_factory.orchestrator.events import Event, EventBus
from dark_factory.store import jsonl_io

FLOW_TYPES = frozenset(
    {"spec", "task", "checks", "checks_aborted", "commit", "review", "qa", "approval", "budget", "stuck"}
)
"""What goes on the timeline. Messages, traces and agent status are left out: they are noise here."""


class Timeline:
    def __init__(self, runtime: Path) -> None:
        self.folder = runtime / "timeline"

    def write(self, event: Event) -> None:
        spec = event.data.get("spec")
        if event.kind not in FLOW_TYPES or not spec:
            return
        jsonl_io.append(
            self.folder / f"{str(spec).upper()}.jsonl",
            {"kind": event.kind, "at": event.at.isoformat(), **event.data},
        )

    def of_spec(self, spec_id: str) -> list[dict[str, Any]]:
        return list(jsonl_io.read(self.folder / f"{spec_id.upper()}.jsonl"))

    def all_items(self) -> Iterator[dict[str, Any]]:
        for file in sorted(self.folder.glob("*.jsonl")) if self.folder.exists() else []:
            yield from jsonl_io.read(file)


def publish_commits(events: EventBus, spec_id: str, action: str, commits: list[CommitInfo], **extras: object) -> None:
    """Timeline `commit` event. `action`: attempt (the executor reported done), integrated (squashed into the
    integration), synced (rebased onto the base, snapshot of all commits) or merged (final snapshot, with
    `merge_sha`). The history keeps git this way because, after the merge, the spec's worktrees and branches are
    deleted."""
    events.publish("commit", spec=spec_id, action=action, commits=[c.as_dict() for c in commits], **extras)


def describe(ev: dict[str, Any], names: dict[str, str]) -> str:
    who = names.get(ev.get("assignee") or ev.get("agent") or "", "")
    kind, action = ev["kind"], ev.get("action")
    if kind == "spec":
        pr = f" ({ev['pr']})" if ev.get("pr") and ev.get("status") in ("pr_open", "merged") else ""
        return f"spec → {ev['status']}{pr}"
    if kind == "task":
        detail = f": {ev['reason']}" if ev.get("reason") else ""
        by = f" by {names.get(ev['by'], ev['by'])}" if ev.get("by") and action == "returned" else ""
        return f"{ev['task']} {action or ev.get('status', '')}{by}{detail}" + (f" · {who}" if who else "")
    if kind == "checks":
        target = f" {ev['task']}" if ev.get("task") else ""
        return f"checks {ev['label']}{target}: {'ok' if ev['ok'] else 'FAILED'} ({ev.get('duration_s', 0)} s)"
    if kind == "review":
        return f"PR review: {ev['decision']} · {names.get(ev['reviewer'], '')}"
    if kind == "qa":
        reasons = f": {'; '.join(ev['reasons'])}" if ev.get("reasons") else ""
        return f"QA: {ev['decision']}{reasons}"
    if kind == "commit":
        shas = ", ".join(str(c["sha"])[:8] for c in ev.get("commits", []))
        target = f" {ev['task']}" if ev.get("task") else ""
        return f"commit {action}{target}: {shas or '—'}"
    if kind == "checks_aborted":
        return f"checks {ev['label']} aborted: {ev.get('error', '')}"
    if kind == "stuck":
        return f"{who or 'agent'} got stuck on {ev['task']}: {ev['reason']}"
    return f"{kind} {action or ''}".strip()


def spans_by_spec(runtime: Path) -> dict[str, list[dict[str, Any]]]:
    """All cost spans with a spec, grouped by spec (id in uppercase), each group in time order.
    For callers that need several specs: reads the traces only once."""
    folder = runtime / "traces"
    groups: dict[str, list[dict[str, Any]]] = {}
    for file in sorted(folder.glob("*.jsonl")) if folder.exists() else []:
        for s in jsonl_io.read(file):
            if s.get("spec"):
                groups.setdefault(str(s["spec"]).upper(), []).append(s)
    return {k: sorted(v, key=lambda s: s["at"]) for k, v in groups.items()}


def last_turn_by_agent(runtime: Path) -> dict[str, datetime]:
    """When each agent finished its last turn (the span is written at the end): the last recorded activity."""
    folder = runtime / "traces"
    last_one: dict[str, datetime] = {}
    for file in sorted(folder.glob("*.jsonl")) if folder.exists() else []:
        for s in jsonl_io.read(file):
            if s.get("agent") and s.get("at"):
                at = datetime.fromisoformat(s["at"])
                if s["agent"] not in last_one or at > last_one[s["agent"]]:
                    last_one[s["agent"]] = at
    return last_one


def spec_spans(runtime: Path, spec_id: str) -> list[dict[str, Any]]:
    """The cost spans (traces) of this spec, in time order."""
    folder = runtime / "traces"
    return sorted(
        (
            s
            for file in (sorted(folder.glob("*.jsonl")) if folder.exists() else [])
            for s in jsonl_io.read(file)
            if str(s.get("spec", "")).upper() == spec_id.upper()
        ),
        key=lambda s: s["at"],
    )


def line_with_cost(runtime: Path, spec_id: str) -> list[dict[str, Any]]:
    """The spec's events in order, each with the spec's accumulated cost up to that point (from spans with `spec`)."""
    events = sorted(Timeline(runtime).of_spec(spec_id), key=lambda e: e["at"])
    spans = spec_spans(runtime, spec_id)
    total, i = 0.0, 0
    for ev in events:
        while i < len(spans) and spans[i]["at"] <= ev["at"]:
            total += float(spans[i].get("cost_usd", 0.0))
            i += 1
        ev["running_cost_usd"] = round(total, 6)
    return events


def spec_milestones(runtime: Path, spec_id: str, names: dict[str, str]) -> list[str]:
    """What strayed from the happy path (returns, failed checks, QA, reviews, stuck agents) and the total cost:
    the "how it went" summary that goes into the knowledge history note."""
    events = line_with_cost(runtime, spec_id)
    milestones = [
        describe(ev, names)
        for ev in events
        if (ev["kind"] == "task" and ev.get("action") in ("returned", "blocked"))
        or (ev["kind"] == "checks" and not ev.get("ok"))
        or ev["kind"] in ("qa", "review", "stuck")
    ]
    if events:
        milestones.append(f"spec cost up to the merge: US$ {events[-1]['running_cost_usd']:.4f}")
    return milestones


def timeline_text(runtime: Path, spec_id: str, names: dict[str, str]) -> str:
    events = line_with_cost(runtime, spec_id)
    if not events:
        return "Empty timeline (events are recorded from this version on)."
    return "\n".join(
        f"{ev['at'][:16].replace('T', ' ')}  US$ {ev['running_cost_usd']:.4f}  {describe(ev, names)}" for ev in events
    )
