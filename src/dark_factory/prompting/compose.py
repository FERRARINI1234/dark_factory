from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable

from dark_factory.catalog.roles import Role
from dark_factory.domain.models import Agent


@dataclass(frozen=True, slots=True)
class SessionContext:
    agent: Agent
    role: Role
    memory: str
    manager: Agent | None
    reports: tuple[Agent, ...]
    handoff: str | None = None
    map_data: str = ""


MAP_LIMIT = 6000
"""The map goes whole into every agent's prompt: above this size it is cut, with a notice (keep it short)."""


def _templates() -> Traversable:
    return resources.files("dark_factory.prompting").joinpath("templates")


def factory_rules() -> str:
    return _templates().joinpath("factory_rules.md").read_text(encoding="utf-8")


def builtin_skills() -> dict[str, str]:
    """Skills the factory itself provides (e.g. knowledge-curate), by name."""
    folder = _templates().joinpath("skills")
    return {
        s.name.removesuffix(".md"): s.read_text(encoding="utf-8") for s in folder.iterdir() if s.name.endswith(".md")
    }


def _map(text: str) -> str:
    text = text.strip()
    if not text:
        return "# Knowledge map\n\n(still empty: the first request builds the knowledge base)"
    if len(text) > MAP_LIMIT:
        text = text[:MAP_LIMIT].rsplit("\n", 1)[0] + "\n\n(map truncated: read the rest with knowledge_read MAP)"
    return f"# Knowledge map\n\n{text}"


def _team(ctx: SessionContext) -> str:
    manager = f"{ctx.manager.name} ({ctx.manager.title})" if ctx.manager else "none: you are at the top (Supervisor)"
    reports = ", ".join(f"{s.name} ({s.title})" for s in ctx.reports) or "none"
    hire = "can" if ctx.agent.can_hire else "cannot"
    limit = f" (at most {ctx.agent.max_reports} reports)" if ctx.agent.can_hire else ""
    return f"- Manager: {manager}\n- Reports: {reports}\n- You {hire} hire new agents{limit}."


def compose_context(ctx: SessionContext) -> str:
    p = ctx.agent
    parts = [
        factory_rules(),
        f"# Who you are\n\nYou are **{p.name}**, {p.title}. Your identifier is `{p.uuid}`.\n\n{p.about}".rstrip()
        + (f"\n\n## Your personality\n{p.personality.strip()}" if p.personality.strip() else ""),
        f"## Your team\n{_team(ctx)}",
        f"## Declared skills\nSkills: {', '.join(p.skills) or '—'}. MCPs: {', '.join(p.mcps) or '—'}.",
        f"# Your role: {ctx.role.name}\n\n{ctx.role.body.strip()}",
        f"# Your memory\n\n{ctx.memory.strip() or '(still empty)'}",
    ]
    builtin = builtin_skills()
    parts.extend(builtin[name].strip() for name in p.skills if name in builtin)
    parts.append(_map(ctx.map_data))
    if ctx.handoff:
        parts.append(
            f"# Continuation\n\nYour previous session was renewed at the context limit. Handoff:\n\n{ctx.handoff}"
        )
    return "\n\n---\n\n".join(parts) + "\n"
