from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.domain.models import (
    APPROVAL_MODES,
    DESTINATION_KINDS,
    Agent,
    Checks,
    Destination,
    Factory,
    Message,
    MessageKind,
    Provider,
    PullRequest,
    Request,
    RoleCatalog,
    Sandbox,
    Spec,
    SpecStatus,
    Task,
    TaskStatus,
)


def _datetime(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def agent_to_meta(p: Agent) -> dict[str, Any]:
    return {
        "uuid": p.uuid,
        "name": p.name,
        "title": p.title,
        "manager": p.manager,
        "provider": p.provider.value,
        "model": p.model,
        "role": p.role,
        "skills": list(p.skills),
        "mcps": list(p.mcps),
        "context_window_max": p.context_window_max,
        "can_hire": p.can_hire,
        "max_reports": p.max_reports,
        "created_by": p.created_by,
        "active": p.active,
    }


def agent_from_meta(meta: dict[str, Any], about: str = "", personality: str = "") -> Agent:
    return Agent(
        uuid=str(meta["uuid"]),
        name=meta["name"],
        title=meta["title"],
        manager=meta.get("manager"),
        provider=Provider(meta["provider"]),
        model=meta["model"],
        role=meta["role"],
        skills=tuple(meta.get("skills") or ()),
        mcps=tuple(meta.get("mcps") or ()),
        context_window_max=int(meta.get("context_window_max", 120_000)),
        can_hire=bool(meta.get("can_hire", False)),
        max_reports=int(meta.get("max_reports", 5)),
        created_by=meta.get("created_by"),
        active=bool(meta.get("active", True)),
        about=about,
        personality=personality,
    )


def factory_to_meta(f: Factory) -> dict[str, Any]:
    return {
        "name": f.name,
        "target_repo": f.target_repo,
        "base_branch": f.base_branch,
        "host": f.host,
        "supervisor": f.supervisor,
        "reviewer": f.reviewer,
        "approval": f.approval,
        "qa": f.qa,
        "qa_command": f.qa_command,
        "role_catalogs": [{"provider": c.provider.value, "path": c.path} for c in f.role_catalogs],
        "external_knowledge": list(f.external_knowledge),
        "compaction_pct": f.compaction_pct,
        "max_parallel": f.max_parallel,
        "budget_usd": f.budget_usd,
        "budget_per_spec_usd": f.budget_per_spec_usd,
        "prices_usd_per_mtok": f.prices_usd_per_mtok,
        "available_mcps": f.available_mcps,
        "available_skills": list(f.available_skills),
        "sandbox": {"deny": list(f.sandbox.deny), "deny_read": list(f.sandbox.deny_read)},
        "notifications": [{"kind": d.kind, "url_env": d.url_env, "events": list(d.events)} for d in f.notifications],
        "isolation": f.isolation,
        "turn_timeout_s": f.turn_timeout_s,
        "provider_retries": list(f.provider_retries),
        "memory_max_lines": f.memory_max_lines,
        "idle_max_hours": f.idle_max_hours,
        "language": f.language,
        "checks": None
        if f.checks is None
        else {
            "command": f.checks.command,
            "timeout_s": f.checks.timeout_s,
            "integration": f.checks.integration,
            "merge": f.checks.merge,
            **({"env": list(f.checks.env)} if f.checks.env else {}),
        },
    }


def _checks(raw: Any) -> Checks | None:
    if not isinstance(raw, dict) or not raw.get("command"):
        return None
    return Checks(
        command=str(raw["command"]),
        timeout_s=int(raw.get("timeout_s", 600)),
        integration=bool(raw.get("integration", True)),
        merge=bool(raw.get("merge", True)),
        env=tuple(str(v) for v in raw.get("env") or ()),
    )


def _choice(value: Any, field_name: str, options: tuple[str, ...]) -> str:
    if value not in options:
        raise ValueError(f"{field_name}: invalid value {value!r} (use {', '.join(options)})")
    return str(value)


def _destination(raw: Any) -> Destination:
    if not isinstance(raw, dict) or raw.get("kind") not in DESTINATION_KINDS or not raw.get("url_env"):
        raise ValueError(
            f"notifications: each destination needs a kind ({', '.join(DESTINATION_KINDS)}) and url_env; got {raw!r}"
        )
    return Destination(raw["kind"], str(raw["url_env"]), tuple(raw.get("events") or ()))


def _sandbox(raw: Any) -> Sandbox:
    if not isinstance(raw, dict):
        return Sandbox()
    deny = tuple(str(c).strip() for c in raw["deny"] or () if str(c).strip()) if "deny" in raw else Sandbox().deny
    deny_read = tuple(str(c).strip() for c in raw.get("deny_read") or () if str(c).strip())
    return Sandbox(deny=deny, deny_read=deny_read)


def factory_from_meta(root: Path, meta: dict[str, Any], description: str = "") -> Factory:
    return Factory(
        root=root,
        name=meta["name"],
        target_repo=meta["target_repo"],
        base_branch=meta.get("base_branch", "main"),
        host=meta.get("host", "auto"),
        supervisor=meta.get("supervisor"),
        reviewer=meta.get("reviewer"),
        approval=_choice(meta.get("approval", "auto"), "approval", APPROVAL_MODES),
        qa=meta.get("qa"),
        qa_command=meta.get("qa_command"),
        role_catalogs=tuple(RoleCatalog(Provider(c["provider"]), c["path"]) for c in meta.get("role_catalogs") or ()),
        external_knowledge=tuple(meta.get("external_knowledge") or ()),
        compaction_pct=int(meta.get("compaction_pct", 80)),
        max_parallel=int(meta.get("max_parallel", 6)),
        budget_usd=meta.get("budget_usd"),
        budget_per_spec_usd=_optional_float(meta.get("budget_per_spec_usd")),
        prices_usd_per_mtok=dict(meta.get("prices_usd_per_mtok") or {}),
        available_mcps=dict(meta.get("available_mcps") or {}),
        available_skills=tuple(meta.get("available_skills") or ()),
        checks=_checks(meta.get("checks")),
        sandbox=_sandbox(meta.get("sandbox")),
        notifications=tuple(_destination(d) for d in meta.get("notifications") or ()),
        isolation=_isolation(meta.get("isolation", "rules")),
        turn_timeout_s=int(meta.get("turn_timeout_s", 1800)),
        provider_retries=tuple(float(x) for x in meta.get("provider_retries", (10, 60, 300))),
        memory_max_lines=int(meta.get("memory_max_lines", 200)),
        idle_max_hours=_optional_float(meta.get("idle_max_hours", 4)),
        language=str(meta.get("language") or "en"),
        description=description,
    )


def spec_to_meta(s: Spec) -> dict[str, Any]:
    return {
        "id": s.id,
        "title": s.title,
        "status": s.status.value,
        "supervisor": s.supervisor,
        "owner": s.owner,
        "created_at": s.created_at.isoformat(),
        "branch": s.branch,
        "pr": {"url": s.pr.url, "status": s.pr.status},
        "cost_usd": round(s.cost_usd, 6),
        "tokens": s.tokens,
        "extra_budget_usd": s.extra_budget_usd,
        "budget_blocked": s.budget_blocked,
        "issue": s.issue,
    }


def spec_from_meta(meta: dict[str, Any], folder: str, body: str) -> Spec:
    pr = meta.get("pr") or {}
    return Spec(
        id=meta["id"],
        title=meta["title"],
        status=SpecStatus(meta["status"]),
        supervisor=meta.get("supervisor"),
        owner=meta.get("owner"),
        created_at=_datetime(meta["created_at"]),
        folder=folder,
        pr=PullRequest(url=pr.get("url"), status=pr.get("status")),
        cost_usd=float(meta.get("cost_usd", 0.0)),
        tokens=int(meta.get("tokens", 0)),
        body=body,
        extra_budget_usd=float(meta.get("extra_budget_usd", 0.0)),
        budget_blocked=bool(meta.get("budget_blocked", False)),
        issue=_optional_text(meta.get("issue")),
    )


def task_to_meta(t: Task) -> dict[str, Any]:
    return {
        "id": t.id,
        "spec": t.spec,
        "title": t.title,
        "assignee": t.assignee,
        "reviewer": t.reviewer,
        "created_by": t.created_by,
        "depends_on": list(t.depends_on),
        "awaiting_review": t.awaiting_review,
        "blocker": t.blocker,
        "commit": t.commit,
        "system": t.system,
        **({"without_changes": True} if t.without_changes else {}),
    }


def task_from_meta(meta: dict[str, Any], status: TaskStatus, body: str) -> Task:
    return Task(
        id=meta["id"],
        spec=meta["spec"],
        title=meta["title"],
        status=status,
        assignee=meta.get("assignee"),
        reviewer=meta.get("reviewer"),
        created_by=meta.get("created_by"),
        depends_on=tuple(meta.get("depends_on") or ()),
        awaiting_review=bool(meta.get("awaiting_review", False)),
        blocker=meta.get("blocker"),
        commit=meta.get("commit"),
        body=body,
        system=meta.get("system"),
        without_changes=bool(meta.get("without_changes", False)),
    )


def message_to_dict(m: Message) -> dict[str, Any]:
    return {
        "id": m.id,
        "sender": m.sender,
        "recipient": m.recipient,
        "kind": m.kind.value,
        "text": m.text,
        "created_at": m.created_at.isoformat(),
        "urgent": m.urgent,
        "spec": m.spec,
        "task": m.task,
    }


def message_from_dict(d: dict[str, Any]) -> Message:
    return Message(
        id=d["id"],
        sender=d["sender"],
        recipient=d["recipient"],
        kind=MessageKind(d["kind"]),
        text=d["text"],
        created_at=_datetime(d["created_at"]),
        urgent=bool(d.get("urgent", False)),
        spec=d.get("spec"),
        task=d.get("task"),
    )


def request_to_meta(d: Request) -> dict[str, Any]:
    return {
        "title": d.title,
        "priority": d.priority,
        "source": d.source,
        "created_at": d.created_at.isoformat(),
        "spec": d.spec,
        "issue": d.issue,
    }


def request_from_meta(file: str, meta: dict[str, Any], text: str) -> Request:
    return Request(
        file=file,
        title=meta.get("title") or Path(file).stem,
        text=text,
        source=meta.get("source", "file"),
        created_at=_datetime(meta["created_at"]) if meta.get("created_at") else datetime.now().astimezone(),
        priority=meta.get("priority", "normal"),
        spec=meta.get("spec"),
        issue=_optional_text(meta.get("issue")),
    )


def _optional_text(value: Any) -> str | None:
    return None if value in (None, "") else str(value)


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _isolation(value: Any) -> str:
    level = str(value or "rules").strip().lower()
    if level not in ("none", "rules", "sandbox"):
        raise ValueError(f"invalid isolation '{value}': use none, rules or sandbox")
    return level
