from __future__ import annotations

import json
import re
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.host_svc.base import HostError, Issue, PullRequestDraft, pr_number, run


def azure_parts(url: str) -> tuple[str, str, str]:
    """(organization, project, repository) from a URL https://dev.azure.com/org/proj/_git/repo."""
    finding = re.search(r"dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/?#]+)", url) or re.search(
        r"([^/.]+)\.visualstudio\.com/([^/]+)/_git/([^/?#]+)", url
    )
    if not finding:
        raise HostError(f"unrecognized Azure DevOps URL: {url}")
    org, project, repo = finding.groups()
    return org, project, repo.removesuffix(".git")


class AzureDevOpsHost:
    """PRs through `az repos` (azure-devops extension)."""

    name = "azure_devops"

    def __init__(self, url_repo: str, cwd: Path) -> None:
        self.org, self.project, self.repo = azure_parts(url_repo)
        self.cwd = cwd

    def _common(self) -> list[str]:
        return ["--org", f"https://dev.azure.com/{self.org}", "--output", "json"]

    async def open_pr(self, draft: PullRequestDraft) -> PullRequest:
        code, out, err = await run(
            self.cwd,
            "az",
            "repos",
            "pr",
            "create",
            "--project",
            self.project,
            "--repository",
            self.repo,
            "--source-branch",
            draft.branch,
            "--target-branch",
            draft.base,
            "--title",
            draft.title,
            "--description",
            draft.body,
            *(["--work-items", draft.issue] if draft.issue else []),
            *self._common(),
        )
        if code != 0:
            raise HostError(f"az repos pr create: {err or out}")
        pr_id = json.loads(out)["pullRequestId"]
        url = f"https://dev.azure.com/{self.org}/{self.project}/_git/{self.repo}/pullrequest/{pr_id}"
        return PullRequest(url=url, status="open")

    async def record_review(self, pr: PullRequest, approved: bool, comments: str) -> None:
        vote = "approve" if approved else "wait-for-author"
        code, out, err = await run(
            self.cwd, "az", "repos", "pr", "set-vote", "--id", pr_number(pr.url), "--vote", vote, *self._common()
        )
        if code != 0:
            raise HostError(f"az repos pr set-vote: {err or out}")

    async def read_issue(self, number: str) -> Issue:
        code, out, err = await run(self.cwd, "az", "boards", "work-item", "show", "--id", number, *self._common())
        if code != 0:
            raise HostError(f"az boards work-item show: {err or out}")
        fields = json.loads(out).get("fields") or {}
        url = f"https://dev.azure.com/{self.org}/{self.project}/_workitems/edit/{number}"
        body = re.sub(r"<[^>]+>", "", fields.get("System.Description") or "")
        return Issue(number, fields.get("System.Title", ""), body.strip(), url)

    async def comment_issue(self, number: str, text: str) -> None:
        code, out, err = await run(
            self.cwd, "az", "boards", "work-item", "update", "--id", number, "--discussion", text, *self._common()
        )
        if code != 0:
            raise HostError(f"az boards work-item update: {err or out}")

    async def state(self, pr: PullRequest) -> str:
        code, out, err = await run(
            self.cwd,
            "az",
            "repos",
            "pr",
            "show",
            "--id",
            pr_number(pr.url),
            "--query",
            "status",
            *self._common(),
        )
        if code != 0:
            raise HostError(f"az repos pr show: {err or out}")
        try:
            status = json.loads(out)
        except ValueError as exc:
            raise HostError(f"az repos pr show returned something unexpected: {out[:200]}") from exc
        return {"completed": "merged", "abandoned": "closed"}.get(status, "open")

    async def merge_commit(self, pr: PullRequest) -> str | None:
        code, out, err = await run(
            self.cwd,
            "az",
            "repos",
            "pr",
            "show",
            "--id",
            pr_number(pr.url),
            "--query",
            "lastMergeCommit.commitId",
            *self._common(),
        )
        if code != 0:
            raise HostError(f"az repos pr show: {err or out}")
        try:
            sha = json.loads(out or "null")
        except ValueError as exc:
            raise HostError(f"az repos pr show returned something unexpected: {out[:200]}") from exc
        return str(sha) if sha else None

    async def merge(self, pr: PullRequest) -> bool:
        code, _, _ = await run(
            self.cwd,
            "az",
            "repos",
            "pr",
            "update",
            "--id",
            pr_number(pr.url),
            "--status",
            "completed",
            *self._common(),
        )
        return code == 0
