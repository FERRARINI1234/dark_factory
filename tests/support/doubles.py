"""In-memory doubles of the ports the orchestrator and the tools use."""

from __future__ import annotations

from dataclasses import dataclass, field

from dark_factory.domain.models import Message, PullRequest
from dark_factory.host_svc.base import HostError, HostPR, Issue, PullRequestDraft


class InMemoryMail:
    """Mail that only keeps the delivered messages, in order."""

    def __init__(self) -> None:
        self.messages: list[Message] = []

    def deliver(self, message: Message) -> None:
        self.messages.append(message)


class NullFlow:
    """Spec flow that neither opens PRs nor merges; it only records what it received."""

    def __init__(self) -> None:
        self.changes: list[str] = []
        self.reviews: list[tuple[str, bool, str]] = []

    async def after_task_change(self, spec_id: str) -> None:
        self.changes.append(spec_id)

    async def after_pr_review(self, spec_id: str, approved: bool, comments: str) -> None:
        self.reviews.append((spec_id, approved, comments))

    async def after_qa(self, spec_id: str, approved: bool, reasons: list[str], qa: str) -> list[str]:
        self.reviews.append((spec_id, approved, "; ".join(reasons)))
        return []

    async def after_owner_decision(self, spec_id: str, approved: bool, reasons: list[str]) -> list[str]:
        self.reviews.append((spec_id, approved, "; ".join(reasons)))
        return []

    async def check_host(self) -> None:
        return None


@dataclass
class FakeHost:
    """In-memory PR host: known issues, recorded PRs and comments, and an optional error when reading the PR
    state. The rest (open, review, merge) goes to the real host, which works on real git."""

    real: HostPR | None = None
    issues: dict[str, Issue] = field(default_factory=dict)
    state_error: HostError | None = None
    fixed_state: str | None = None
    merge_errors: list[HostError] = field(default_factory=list)
    """Each merge consumes the first error of the list, if any; when empty, the merge goes to the real host."""
    merge_blocked: bool = False
    asks: list[PullRequestDraft] = field(default_factory=list)
    comments: list[tuple[str, str]] = field(default_factory=list)
    name: str = "fake"

    def _host(self) -> HostPR:
        assert self.real is not None, "FakeHost has no real host to delegate to"
        return self.real

    async def read_issue(self, number: str) -> Issue:
        if number not in self.issues:
            raise HostError(f"issue {number} does not exist")
        return self.issues[number]

    async def comment_issue(self, number: str, text: str) -> None:
        self.comments.append((number, text))

    async def open_pr(self, ask: PullRequestDraft) -> PullRequest:
        self.asks.append(ask)
        return await self._host().open_pr(ask)

    async def record_review(self, pr: PullRequest, approved: bool, comments: str) -> None:
        await self._host().record_review(pr, approved, comments)

    async def merge(self, pr: PullRequest) -> bool:
        if self.merge_errors:
            raise self.merge_errors.pop(0)
        if self.merge_blocked:
            return False
        return await self._host().merge(pr)

    async def merge_commit(self, pr: PullRequest) -> str | None:
        return await self._host().merge_commit(pr)

    async def state(self, pr: PullRequest) -> str:
        if self.state_error is not None:
            raise self.state_error
        return self.fixed_state or await self._host().state(pr)
