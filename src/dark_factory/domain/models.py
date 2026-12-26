from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class Provider(StrEnum):
    CLAUDE = "claude"
    CURSOR = "cursor"
    OPENCODE = "opencode"
    ANTIGRAVITY = "antigravity"


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class TaskStatus(StrEnum):
    TODO = "todo"
    DOING = "doing"
    BLOCKED = "blocked"
    DONE = "done"


class SpecStatus(StrEnum):
    DRAFT = "draft"
    IN_PROGRESS = "in_progress"
    STUCK = "stuck"
    TASKS_DONE = "tasks_done"
    IN_QA = "in_qa"
    PR_OPEN = "pr_open"
    IN_REVIEW = "in_review"
    CHANGES_REQUESTED = "changes_requested"
    APPROVED = "approved"
    AWAITING_OWNER = "awaiting_owner"
    AWAITING_POLICY = "awaiting_policy"
    MERGED = "merged"
    ARCHIVED = "archived"


class MessageKind(StrEnum):
    ASSIGNMENT = "assignment"
    MESSAGE = "message"
    COMPLETION = "completion"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class Agent:
    uuid: str
    name: str
    title: str
    provider: Provider
    model: str
    role: str
    manager: str | None = None
    skills: tuple[str, ...] = ()
    mcps: tuple[str, ...] = ()
    context_window_max: int = 120_000
    can_hire: bool = False
    max_reports: int = 5
    created_by: str | None = None
    active: bool = True
    about: str = ""
    personality: str = ""
    """Tone, values, work style and collaboration. Goes into the prompt; the manager can change it."""

    @property
    def slug(self) -> str:
        return f"{self.uuid}-{slugify(self.name)}"


def worktree_name(p: Agent) -> str:
    """Name of the agent's worktree folder and branches: first name + UUID prefix (unique and readable)."""
    return f"{slugify(p.name).split('-')[0]}-{p.uuid[:8]}"


@dataclass(frozen=True, slots=True)
class RoleCatalog:
    provider: Provider
    path: str


@dataclass(frozen=True, slots=True)
class Checks:
    """Deterministic check run by the orchestrator (e.g. the target's test suite)."""

    command: str
    timeout_s: int = 600
    integration: bool = True
    merge: bool = True
    env: tuple[str, ...] = ()
    """Extra environment variables the checks receive (the rest of the factory environment, tokens included, is
    left out)."""


DEFAULT_DENY = ("dark-factory", "sudo", "git push", "git rebase", "git worktree")


@dataclass(frozen=True, slots=True)
class Sandbox:
    """Shell commands denied to agents and extra paths they cannot read (on top of the default ones)."""

    deny: tuple[str, ...] = DEFAULT_DENY
    deny_read: tuple[str, ...] = ()


DESTINATION_KINDS = ("slack", "discord", "teams", "ntfy", "webhook")
APPROVAL_MODES = ("auto", "owner", "host")


@dataclass(frozen=True, slots=True)
class Destination:
    """Where notifications go. The URL lives in an environment variable (`url_env`), never in the file.
    Empty `events` receives all of them."""

    kind: str
    url_env: str
    events: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Factory:
    root: Path
    name: str
    target_repo: str
    base_branch: str = "main"
    host: str = "auto"
    supervisor: str | None = None
    reviewer: str | None = None
    approval: str = "auto"
    """auto: the factory merges what the reviewer approves. owner: waits for the owner's approval (card, CLI or MCP).
    host: the PR stays open and the owner merges it on GitHub or Azure DevOps; the factory detects it and moves on."""
    qa: str | None = None
    """QA agent: approves or rejects the spec before the PR. Without one, only `qa_command` (if any) runs."""
    qa_command: str | None = None
    """Smoke test of the target run on the integration branch before the PR (e.g. `uv run python -m app --smoke`)."""
    role_catalogs: tuple[RoleCatalog, ...] = ()
    external_knowledge: tuple[str, ...] = ()
    compaction_pct: int = 80
    max_parallel: int = 6
    budget_usd: float | None = None
    budget_per_spec_usd: float | None = None
    prices_usd_per_mtok: dict[str, dict[str, float]] = field(default_factory=dict)
    available_mcps: dict[str, dict[str, Any]] = field(default_factory=dict)
    available_skills: tuple[str, ...] = ()
    checks: Checks | None = None
    sandbox: Sandbox = Sandbox()
    notifications: tuple[Destination, ...] = ()
    isolation: str = "rules"
    """none | rules | sandbox (see docs/ISOLATION.md)."""
    turn_timeout_s: int = 1800
    provider_retries: tuple[float, ...] = (10, 60, 300)
    memory_max_lines: int = 200
    idle_max_hours: float | None = 4
    language: str = "en"
    description: str = ""


@dataclass(frozen=True, slots=True)
class PullRequest:
    url: str | None = None
    status: str | None = None


@dataclass(frozen=True, slots=True)
class Spec:
    id: str
    title: str
    status: SpecStatus
    supervisor: str | None
    owner: str | None
    created_at: datetime
    folder: str
    pr: PullRequest = PullRequest()
    cost_usd: float = 0.0
    tokens: int = 0
    body: str = ""
    extra_budget_usd: float = 0.0
    """Sum of the owner's budget raises above the factory's `budget_per_spec_usd`."""
    budget_blocked: bool = False
    """Budget reached: no agent is woken by a message about this spec until the owner raises it."""
    issue: str | None = None
    """Issue or work item that the spec's PR closes (comes from the request)."""

    @property
    def branch(self) -> str:
        return f"factory/{self.id.lower()}/integration"


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    spec: str
    title: str
    status: TaskStatus
    assignee: str | None = None
    reviewer: str | None = None
    created_by: str | None = None
    depends_on: tuple[str, ...] = ()
    awaiting_review: bool = False
    blocker: str | None = None
    commit: str | None = None
    body: str = ""
    system: str | None = None  # task created by the factory: "sync" or "merge_checks"
    without_changes: bool = False
    """The reviewer accepted it with no repository change (a knowledge map, an analysis): done without a commit."""


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    sender: str
    recipient: str
    kind: MessageKind
    text: str
    created_at: datetime
    urgent: bool = False
    spec: str | None = None
    task: str | None = None


@dataclass(frozen=True, slots=True)
class Span:
    span_id: str
    exec_id: str
    agent: str
    kind: str
    name: str
    start: datetime
    end: datetime | None = None
    parent: str | None = None
    spec: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cache: int = 0
    cost_usd: float = 0.0
    estimated: bool = False
    error: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Request:
    file: str
    title: str
    text: str
    source: str
    created_at: datetime
    priority: str = "normal"
    spec: str | None = None
    issue: str | None = None
    """Number of the issue (GitHub) or work item (Azure DevOps) the request came from."""


def slugify(text: str) -> str:
    base = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "unnamed"
