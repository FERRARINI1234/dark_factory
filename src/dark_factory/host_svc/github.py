from __future__ import annotations

import json
import re
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.host_svc.base import HostError, Issue, PullRequestDraft, pr_number, run


def repo_github(url: str) -> str:
    finding = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    if not finding:
        raise HostError(f"unrecognized GitHub URL: {url}")
    return finding.group(1)


class GitHubHost:
    """PRs through `gh`. The review becomes a comment: GitHub does not let an account approve its own PR."""

    name = "github"

    def __init__(self, url_repo: str, cwd: Path) -> None:
        self.repo = repo_github(url_repo)
        self.cwd = cwd

    async def open_pr(self, draft: PullRequestDraft) -> PullRequest:
        code, out, err = await run(
            self.cwd,
            "gh",
            "pr",
            "create",
            "--repo",
            self.repo,
            "--head",
            draft.branch,
            "--base",
            draft.base,
            "--title",
            draft.title,
            "--body",
            f"{draft.body}\n\nCloses #{draft.issue}" if draft.issue else draft.body,
        )
        if code != 0:
            raise HostError(f"gh pr create: {err or out}")
        return PullRequest(url=out.splitlines()[-1], status="open")

    async def record_review(self, pr: PullRequest, approved: bool, comments: str) -> None:
        verdict = "Approved by the factory reviewer" if approved else "Changes requested by the factory reviewer"
        code, out, err = await run(
            self.cwd,
            "gh",
            "pr",
            "comment",
            pr_number(pr.url),
            "--repo",
            self.repo,
            "--body",
            f"**{verdict}**\n\n{comments}",
        )
        if code != 0:
            raise HostError(f"gh pr comment: {err or out}")

    async def read_issue(self, number: str) -> Issue:
        code, out, err = await run(
            self.cwd, "gh", "issue", "view", number, "--repo", self.repo, "--json", "title,body,url"
        )
        if code != 0:
            raise HostError(f"gh issue view: {err or out}")
        data = json.loads(out)
        return Issue(number, data.get("title", ""), data.get("body") or "", data.get("url", ""))

    async def comment_issue(self, number: str, text: str) -> None:
        code, out, err = await run(self.cwd, "gh", "issue", "comment", number, "--repo", self.repo, "--body", text)
        if code != 0:
            raise HostError(f"gh issue comment: {err or out}")

    async def state(self, pr: PullRequest) -> str:
        code, out, err = await run(
            self.cwd, "gh", "pr", "view", pr_number(pr.url), "--repo", self.repo, "--json", "state", "-q", ".state"
        )
        if code != 0:
            raise HostError(f"gh pr view: {err or out}")
        return {"MERGED": "merged", "CLOSED": "closed"}.get(out.strip(), "open")

    async def merge_commit(self, pr: PullRequest) -> str | None:
        code, out, err = await run(
            self.cwd,
            "gh",
            "pr",
            "view",
            pr_number(pr.url),
            "--repo",
            self.repo,
            "--json",
            "mergeCommit",
            "-q",
            '.mergeCommit.oid // ""',
        )
        if code != 0:
            raise HostError(f"gh pr view: {err or out}")
        return out.strip() or None

    async def merge(self, pr: PullRequest) -> bool:
        code, _, _ = await run(self.cwd, "gh", "pr", "merge", pr_number(pr.url), "--repo", self.repo, "--merge")
        return code == 0
