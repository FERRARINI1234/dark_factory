"""Spec history: everything that happened to a spec, from the request to the merge — numbers, stages, tasks with
their markers, and commits (the integrated ones and the replaced ones, with the reason).

`build_history` is pure (it receives everything, including `now`); `read_history` reads the factory files and calls
it. Commits come from the timeline's `commit` events, recorded while git still had them: after the merge, the spec's
worktrees and branches are deleted.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dark_factory.domain.models import Spec, SpecStatus, Task, TaskStatus
from dark_factory.host_svc.base import commit_url
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.timeline import Timeline, describe, spec_spans

SYNC = "sync"
OLD_FORMAT_WARNING = "commits are not recorded for specs older than 0.6.0"
CURRENT, PENDING, REPLACED = "current", "pending", "replaced"
"""Situation of a commit: in the integration branch, attempt under review, or replaced (with a reason)."""
TASK_MARKERS = frozenset({"created", "started", "returned", "blocked"})


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    spec: Spec
    tasks: Sequence[Task]
    events: Sequence[dict[str, Any]]
    """The spec's timeline events, in time order."""
    spans: Sequence[dict[str, Any]]
    """The spec's cost spans (with `task` when the turn was for a task)."""
    names: Mapping[str, str]


def build_history(e: HistoryEntry, now: datetime) -> dict[str, Any]:
    commits, merge_sha = _commits(e)
    closed, end = spec_end(e, now)
    return {
        "spec": {
            "id": e.spec.id,
            "title": e.spec.title,
            "status": e.spec.status.value,
            "created_at": e.spec.created_at.isoformat(),
            "pr": e.spec.pr.url,
            "issue": e.spec.issue,
        },
        "generated_at": now.isoformat(),
        "start": e.spec.created_at.isoformat(),
        "end": end.isoformat(),
        "closed": closed,
        "numbers": _numbers(e, commits, _duration(e, end)),
        "trace": {**_trace(e, commits, merge_sha), "squashed": _squashed(e)},
        "stages": _stages(e, merge_sha),
        "tasks": _tasks(e),
        "commits": commits,
        "merge_sha": merge_sha,
        "notice": _notice(e),
    }


def read_history(store: FactoryStore, spec_id: str, now: datetime) -> dict[str, Any]:
    """Reads the spec, tasks, timeline and traces. `NotFound` if the spec does not exist."""
    spec = store.get_spec(spec_id)
    names = {p.uuid: p.name for p in store.list_agents()}
    return build_history(spec_entry(store, spec, spec_spans(store.runtime, spec.id), names), now)


def spec_entry(
    store: FactoryStore, spec: Spec, spans: Sequence[dict[str, Any]], names: Mapping[str, str]
) -> HistoryEntry:
    """The spec's tasks and timeline (in time order), with the spans and names the caller already read."""
    events = sorted(Timeline(store.runtime).of_spec(spec.id), key=lambda ev: datetime.fromisoformat(ev["at"]))
    return HistoryEntry(spec, store.list_tasks(spec.id), events, spans, names)


# ---------- commits ----------


def _commits(e: HistoryEntry) -> tuple[list[dict[str, Any]], str | None]:
    """Each sha seen, once, with its situation: `current` (in the latest snapshot of the integration branch),
    `pending` (attempt still under review) or `replaced`, with the reason (attempt returned, new attempt or rewritten
    by the sync)."""
    seen_items: dict[str, dict[str, Any]] = {}
    current_items: set[str] = set()
    last_attempt: dict[str, str] = {}
    reasons: dict[str, str] = {}
    absorbed: set[str] = set()
    """Attempts that became the squash: they already show up as a task marker; in the list they would only add noise."""
    merge_sha: str | None = None
    for ev in e.events:
        if ev["kind"] == "task" and ev.get("action") == "returned" and ev.get("task") in last_attempt:
            reasons[last_attempt.pop(ev["task"])] = "attempt returned"
            continue
        if ev["kind"] != "commit":
            continue
        items_list = ev.get("commits", [])
        for c in items_list:
            seen_items.setdefault(c["sha"], {**c, "task": c.get("task") or ev.get("task"), "at": ev["at"]})
        action = ev.get("action")
        if action == "attempt":
            for c in items_list:
                task = ev.get("task") or c.get("task")
                previous = last_attempt.get(task)
                if previous and previous != c["sha"]:
                    reasons[previous] = "new attempt"  # reported again without being returned
                last_attempt[task] = c["sha"]
        elif action == "integrated":
            if (attempt := last_attempt.pop(str(ev.get("task")), None)) is not None:
                absorbed.add(attempt)
            current_items |= {c["sha"] for c in items_list}
        elif action in ("synced", "merged"):
            new_ones = {c["sha"] for c in items_list}
            for sha in current_items - new_ones:
                reasons[sha] = "rewritten by the sync"
            current_items = new_ones
            merge_sha = ev.get("merge_sha") or merge_sha
    pending_ones = set(last_attempt.values())
    visible = (c for sha, c in seen_items.items() if sha not in absorbed or sha in current_items)
    return [_commit(c, current_items, pending_ones, reasons, e.spec.pr.url) for c in visible], merge_sha


def _commit(
    c: dict[str, Any], current_items: set[str], pending_ones: set[str], reasons: Mapping[str, str], pr: str | None
) -> dict[str, Any]:
    sha = c["sha"]
    situation = CURRENT if sha in current_items else PENDING if sha in pending_ones else REPLACED
    return {
        "sha": sha,
        "short": sha[:7],
        "task": c.get("task"),
        "message": c.get("message", ""),
        "author": c.get("author", ""),
        "added": int(c.get("added", 0)),
        "removed": int(c.get("removed", 0)),
        "files": list(c.get("files", [])),
        "at": c["at"],
        "situation": situation,
        "reason": reasons.get(sha) if situation == REPLACED else None,
        "url": commit_url(pr, sha) if situation == CURRENT else None,
    }


# ---------- numbers ----------


def _numbers(e: HistoryEntry, commits: Sequence[dict[str, Any]], duration_s: float) -> dict[str, Any]:
    current = [c for c in commits if c["situation"] == CURRENT]
    returned = [ev["task"] for ev in e.events if ev["kind"] == "task" and ev.get("action") == "returned"]
    checks = [ev for ev in e.events if ev["kind"] == "checks"]
    reviews = [ev for ev in e.events if ev["kind"] == "review"]
    qa = Counter(ev.get("decision") for ev in e.events if ev["kind"] == "qa")
    return {
        "tasks": {
            "work": sum(1 for t in e.tasks if not t.system),
            "system": sum(1 for t in e.tasks if t.system),
        },
        "commits": {
            "current": len(current),
            "replaced": sum(1 for c in commits if c["situation"] == REPLACED),
            "added": sum(c["added"] for c in current),
            "removed": sum(c["removed"] for c in current),
        },
        "returns": {"total": len(returned), "tasks": sorted(set(returned))},
        "checks": {
            "ok": sum(1 for g in checks if g.get("ok")),
            "failed": sum(1 for g in checks if not g.get("ok")),
            "aborted": sum(1 for ev in e.events if ev["kind"] == "checks_aborted"),
        },
        "reviews": {
            "total": len(reviews),
            "changes_requested": sum(1 for r in reviews if r.get("decision") != "approve"),
        },
        "qa": {"approve": qa["approve"], "reject": qa["reject"]},
        "duration_s": round(duration_s),
        "cost": _cost(e.spans),
    }


def _cost(spans: Sequence[dict[str, Any]]) -> dict[str, Any]:
    total = sum(float(s.get("cost_usd", 0.0)) for s in spans)
    with_task = cost_per_task(spans)
    largest = max(with_task.items(), key=lambda kv: kv[1], default=None)
    return {
        "total_usd": round(total, 6),
        "without_task_usd": round(total - sum(with_task.values()), 6),
        "largest": {"task": largest[0], "usd": round(largest[1], 6), "fraction": largest[1] / total if total else 0.0}
        if largest and largest[1] > 0
        else None,
    }


def cost_per_task(spans: Sequence[dict[str, Any]]) -> dict[str, float]:
    total: defaultdict[str, float] = defaultdict(float)
    for s in spans:
        if s.get("task"):
            total[s["task"]] += float(s.get("cost_usd", 0.0))
    return dict(total)


def spec_numbers(e: HistoryEntry, now: datetime) -> dict[str, Any]:
    """Only the history numbers (the same as `build_history`), without markers, stages or texts: for aggregating
    many specs, as the report does."""
    commits, _ = _commits(e)
    _, end = spec_end(e, now)
    return _numbers(e, commits, _duration(e, end))


def _duration(e: HistoryEntry, end: datetime) -> float:
    """From the request to `end`; never negative (a spec with `created_at` after its first event)."""
    return max(0.0, (end - e.spec.created_at).total_seconds())


def spec_end(e: HistoryEntry, now: datetime) -> tuple[bool, datetime]:
    """Until the merge (the `spec` merged event) or until now. A closed spec without that event: until its last
    event."""
    merge = next((ev for ev in e.events if ev["kind"] == "spec" and ev.get("status") == "merged"), None)
    if merge:
        return True, datetime.fromisoformat(merge["at"])
    if e.spec.status in (SpecStatus.MERGED, SpecStatus.ARCHIVED):
        return True, datetime.fromisoformat(e.events[-1]["at"]) if e.events else e.spec.created_at
    return False, now


def _notice(e: HistoryEntry) -> str | None:
    done_items = any(t.status is TaskStatus.DONE and not t.system for t in e.tasks)
    recorded = any(ev["kind"] == "commit" for ev in e.events)
    return OLD_FORMAT_WARNING if done_items and not recorded else None


# ---------- stages ("Path of the spec") ----------


def _stages(e: HistoryEntry, merge_sha: str | None) -> list[dict[str, Any]]:
    evs = e.events
    stages: list[dict[str, Any]] = [_stage("Request", e.spec.created_at.isoformat(), None, _issue(e.spec.issue))]
    tasks = [ev for ev in evs if ev["kind"] == "task"]
    if tasks:
        work = [t for t in e.tasks if not t.system]
        people = {t.assignee for t in work if t.assignee}
        stages.append(
            _stage(
                "Tasks",
                tasks[0]["at"],
                tasks[-1]["at"],
                f"{len(work)} task(s), {len(people)} agent(s)",
            )
        )
    conflict = any(t.system == SYNC for t in e.tasks)
    sync = [ev for ev in evs if ev["kind"] == "commit" and ev.get("action") == "synced"]
    when = sync[0]["at"] if sync else (tasks[-1]["at"] if tasks else None)
    if when and (sync or conflict):
        note = "conflict resolved" if conflict else "automatic rebase"
        stages.append(_stage("Sync", when, sync[-1]["at"] if len(sync) > 1 else None, note, conflict))
    qa = [ev for ev in evs if ev["kind"] == "qa"]
    if qa:
        rejected = sum(1 for ev in qa if ev.get("decision") == "reject")
        last = "approved" if qa[-1].get("decision") == "approve" else "rejected"
        note = f"rejected {rejected}x, then {last}" if rejected else "approved"
        stages.append(_stage("QA", qa[0]["at"], qa[-1]["at"] if len(qa) > 1 else None, note, bool(rejected)))
    pr = next((ev for ev in evs if ev["kind"] == "spec" and ev.get("status") == "pr_open"), None)
    if pr:
        stages.append(_stage(_pr_name(pr.get("pr") or e.spec.pr.url), pr["at"], None, "open"))
    reviews = [ev for ev in evs if ev["kind"] == "review"]
    if reviews:
        asks = sum(1 for ev in reviews if ev.get("decision") != "approve")
        note = f"{asks} change request(s)" if asks else "approved"
        end = reviews[-1]["at"] if len(reviews) > 1 else None
        stages.append(_stage("Review", reviews[0]["at"], end, note, bool(asks)))
    owner = [ev for ev in evs if ev["kind"] == "approval"]
    if owner:
        approved = owner[-1].get("decision") == "approve"
        stages.append(_stage("Owner", owner[-1]["at"], None, "approved" if approved else "rejected", not approved))
    merge = next((ev for ev in evs if ev["kind"] == "spec" and ev.get("status") == "merged"), None)
    if merge:
        stages.append(_stage("Merge", merge["at"], None, merge_sha[:7] if merge_sha else ""))
    return sorted(stages, key=lambda et: datetime.fromisoformat(et["start"]))


def _stage(name: str, start: str, end: str | None, note: str | None, alert: bool = False) -> dict[str, Any]:
    return {"name": name, "start": start, "end": end, "note": note or "", "alert": alert}


def _issue(issue: str | None) -> str:
    return f"issue #{issue}" if issue and issue.isdigit() else (f"issue {issue}" if issue else "")


def pr_number(url: str | None) -> str | None:
    """The number at the end of the PR URL (GitHub, Azure DevOps and the local host); None if there is none."""
    number = (url or "").rstrip("/").rsplit("/", 1)[-1]
    return number if number.isdigit() else None


def _pr_name(url: str | None) -> str:
    number = pr_number(url)
    return f"PR #{number}" if number else "PR"


# ---------- tasks over time ----------


def _squashed(e: HistoryEntry) -> bool:
    """The host squashed or rebased the PR on merge: the task commits are kept only in the PR."""
    return any(ev["kind"] == "commit" and ev.get("squashed") for ev in e.events)


def _trace(e: HistoryEntry, commits: Sequence[dict[str, Any]], merge_sha: str | None) -> dict[str, Any]:
    """The big picture: the spec became these tasks, each implemented in these commit(s), inside this PR.
    Only current commits (and those under review); replaced ones stay in the history. A system task without a
    commit (a sync, for example) is left out."""
    by_task: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in commits:
        if c["situation"] != REPLACED and c["task"]:
            by_task[c["task"]].append({k: c[k] for k in ("sha", "short", "url", "situation")})
    returns = Counter(ev.get("task") for ev in e.events if ev["kind"] == "task" and ev.get("action") == "returned")
    return {
        "pr": {"url": e.spec.pr.url, "number": pr_number(e.spec.pr.url), "status": e.spec.pr.status},
        "merge_sha": merge_sha,
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "system": t.system,
                "status": t.status.value,
                "returns": returns[t.id],
                "commits": by_task.get(t.id, []),
            }
            for t in e.tasks
            if not t.system or by_task.get(t.id)
        ],
    }


def _tasks(e: HistoryEntry) -> list[dict[str, Any]]:
    costs = cost_per_task(e.spans)
    by_task: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in e.events:
        if (marker := _marker(ev, e.names)) is not None:
            by_task[ev["task"]].append(marker)
    lines = []
    for t in e.tasks:
        markers = by_task.get(t.id, [])
        commits = sum(1 for m in markers if m["kind"] == "commit")
        returns = sum(1 for m in markers if m["kind"] == "returned")
        summary = f"{commits} commit(s)" + (f" · returned {returns}x" if returns else "")
        lines.append(
            {
                "id": t.id,
                "title": t.title,
                "assignee": e.names.get(t.assignee or "", None),
                "system": t.system,
                "status": t.status.value,
                "cost_usd": round(costs.get(t.id, 0.0), 6),
                "start": markers[0]["at"] if markers else None,
                "end": markers[-1]["at"] if markers else None,
                "summary": summary,
                "markers": markers,
            }
        )
    return lines


def _marker(ev: dict[str, Any], names: Mapping[str, str]) -> dict[str, Any] | None:
    if not ev.get("task"):
        return None
    kind = ev["kind"]
    if kind == "task":
        name = ev.get("action") if ev.get("action") in TASK_MARKERS else None
    elif kind == "commit" and ev.get("action") in ("attempt", "integrated"):
        name = "attempt" if ev["action"] == "attempt" else "commit"
    elif kind == "checks":
        name = "checks_ok" if ev.get("ok") else "checks_failed"
    elif kind == "checks_aborted":
        name = "checks_aborted"
    elif kind == "stuck":
        name = "stuck"
    else:
        name = None
    if name is None:
        return None
    shas = [c["sha"] for c in ev.get("commits", [])]
    return {"at": ev["at"], "kind": name, "text": describe(ev, dict(names)), "sha": shas[0] if shas else None}


# ---------- text (CLI and MCP) ----------


def history_text(d: Mapping[str, Any]) -> str:
    s, n = d["spec"], d["numbers"]
    hours, rest = divmod(n["duration_s"] // 60, 60)
    duration = f"{hours} h {rest:02d}" if hours else f"{rest} min"
    cost = n["cost"]
    largest = f" ({cost['largest']['fraction']:.0%} on {cost['largest']['task']})" if cost["largest"] else ""
    lines = [
        f"{s['id']} · {s['title']} · {s['status']}",
        f"Tasks: {n['tasks']['work']} work, {n['tasks']['system']} system",
        f"Commits: {n['commits']['current']} (+{n['commits']['added']} -{n['commits']['removed']}), "
        f"{n['commits']['replaced']} replaced",
        f"Returns: {n['returns']['total']}"
        + (f" ({', '.join(n['returns']['tasks'])})" if n["returns"]["tasks"] else ""),
        f"Checks: {n['checks']['ok']} ok, {n['checks']['failed']} failed"
        + (f", {n['checks']['aborted']} aborted" if n["checks"]["aborted"] else ""),
        f"PR reviews: {n['reviews']['total']} ({n['reviews']['changes_requested']} change request(s))",
        f"Duration: {duration}{'' if d['closed'] else ' (in progress)'}",
        f"Cost: US$ {cost['total_usd']:.2f}{largest}",
    ]
    if d["notice"]:
        lines.append(f"Notice: {d['notice']}")
    lines += ["", *_trace_text(d)]
    lines.append(
        "\nPath: " + " → ".join(f"{et['name']}" + (f" ({et['note']})" if et["note"] else "") for et in d["stages"])
    )
    lines.append("\nTasks:")
    for t in d["tasks"]:
        who = t["assignee"] or "unassigned"
        lines.append(f"  {t['id']} {t['title']} · {who} · {t['summary']} · US$ {t['cost_usd']:.2f}")
    lines.append("\nAll commits:")
    for c in d["commits"]:
        situation = {CURRENT: "", PENDING: " [under review]"}.get(c["situation"], f" [replaced: {c['reason']}]")
        lines.append(f"  {c['short']} {c['task'] or '—'} {c['message']} (+{c['added']} -{c['removed']}){situation}")
    return "\n".join(lines)


def _trace_text(d: Mapping[str, Any]) -> list[str]:
    r, s = d["trace"], d["spec"]
    pr = r["pr"]
    situation = {"open": "open", "merged": "merged", "closed": "closed without merge"}.get(pr["status"] or "", "")
    if pr["url"]:
        name = f"PR #{pr['number']}" if pr["number"] else "PR"
        head = (
            f"{name}{f' · {situation}' if situation else ''}"
            + (f" (merge {r['merge_sha'][:7]})" if r["merge_sha"] else "")
            + (" · squashed: the task commits are kept in the PR" if r.get("squashed") else "")
        )
    else:
        head = "PR not opened yet"
    lines = ["Trace:", f"{s['id']} · {s['title']}", f"└─ {head}"]
    for i, t in enumerate(r["tasks"]):
        branch_name = "└─" if i == len(r["tasks"]) - 1 else "├─"
        shas = ", ".join(c["short"] + (" (under review)" if c["situation"] == PENDING else "") for c in t["commits"])
        returned = f" ({t['returns']} return(s))" if t["returns"] else ""
        lines.append(f"   {branch_name} {t['id']} {t['title']} · {shas or 'no commit'}{returned}")
    return lines
