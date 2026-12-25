from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from dark_factory.domain.models import PullRequest


class HostError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PullRequestDraft:
    branch: str
    base: str
    title: str
    body: str
    issue: str | None = None
    """Issue (GitHub) or work item (Azure DevOps) that the PR closes."""


@dataclass(frozen=True, slots=True)
class Issue:
    number: str
    title: str
    body: str
    url: str


ISSUE_PATTERNS = (
    re.compile(r"github\.com/[^/\s]+/[^/\s]+/issues/(\d+)"),
    re.compile(r"/_workitems/edit/(\d+)"),
    re.compile(r"\bAB#(\d+)\b"),
    re.compile(r"(?<![\w/&])#(\d+)\b"),
)


class InvalidIssue(ValueError):
    pass


def issue_number(value: str | None) -> str | None:
    """'#12', '12' or empty; anything else is refused (the number goes into the PR body and to gh/az)."""
    number = (value or "").strip().lstrip("#")
    if not number:
        return None
    if not re.fullmatch(r"\d{1,9}", number):
        raise InvalidIssue(f"invalid issue '{value}': pass just the number, like 12 or #12")
    return number


def cited_issue(text: str) -> str | None:
    """Number of the first issue cited in the text: a GitHub issue URL, an Azure DevOps work item URL, AB#N or #N."""
    for pattern in ISSUE_PATTERNS:
        if finding := pattern.search(text):
            return finding.group(1)
    return None


class HostPR(Protocol):
    """Where the target repository lives: open the PR, record the agent's review and merge."""

    name: str

    async def open_pr(self, draft: PullRequestDraft) -> PullRequest: ...
    async def record_review(self, pr: PullRequest, approved: bool, comments: str) -> None: ...
    async def merge(self, pr: PullRequest) -> bool:
        """True if it merged; False if a host policy blocked it (awaiting_policy)."""
        ...

    async def state(self, pr: PullRequest) -> str:
        """'open', 'merged' or 'closed' (without merge): used in `host` approval mode."""
        ...

    async def merge_commit(self, pr: PullRequest) -> str | None:
        """The commit the merge created on the base branch, as the host reports it; None if unknown."""
        ...

    async def read_issue(self, number: str) -> Issue: ...
    async def comment_issue(self, number: str, text: str) -> None: ...


async def run(cwd: Path, *args: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    return proc.returncode or 0, out.decode().strip(), err.decode().strip()


def pr_number(url: str | None) -> str:
    finding = re.search(r"/(\d+)/?$", url or "")
    if not finding:
        raise HostError(f"cannot find the PR number in {url!r}")
    return finding.group(1)


def commit_url(pr_url: str | None, sha: str) -> str | None:
    """The commit on the host, derived from the PR URL: GitHub (`…/pull/N`) and Azure DevOps
    (`…/_git/repo/pullrequest/N`). Local host, or an unrecognized URL: None."""
    finding = re.match(r"(https?://.+?)/(?:pull|pullrequest)/\d+/?$", pr_url or "")
    return f"{finding.group(1)}/commit/{sha}" if finding else None
