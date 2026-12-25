from __future__ import annotations

import json
from pathlib import Path

from dark_factory.domain.models import PullRequest
from dark_factory.git_svc.worktrees import git
from dark_factory.host_svc.base import HostError, Issue, PullRequestDraft, pr_number, run


class LocalHost:
    """Target repository without a PR host (local path or bare repo): the PR is a record in .runtime/prs and the
    merge is a fast-forward of the base branch on the remote."""

    name = "local"

    def __init__(self, repo_bare: Path, runtime: Path) -> None:
        self.repo = repo_bare
        self.folder = runtime / "prs"

    def _file(self, pr: PullRequest) -> Path:
        return self.folder / f"{pr_number(pr.url)}.json"

    async def open_pr(self, draft: PullRequestDraft) -> PullRequest:
        self.folder.mkdir(parents=True, exist_ok=True)
        number = len(list(self.folder.glob("*.json"))) + 1
        pr = PullRequest(url=f"local://pr/{number}", status="open")
        data = {"branch": draft.branch, "base": draft.base, "title": draft.title, "body": draft.body}
        self._file(pr).write_text(json.dumps({**data, "reviews": []}, ensure_ascii=False, indent=2))
        return pr

    async def record_review(self, pr: PullRequest, approved: bool, comments: str) -> None:
        data = json.loads(self._file(pr).read_text())
        data["reviews"].append({"approved": approved, "comments": comments})
        self._file(pr).write_text(json.dumps(data, ensure_ascii=False, indent=2))

    async def merge_commit(self, pr: PullRequest) -> str | None:
        """The local merge is a fast-forward made by the factory: git finds it, there is nothing to ask."""
        return None

    async def read_issue(self, number: str) -> Issue:
        raise HostError("the local host has no issues")

    async def comment_issue(self, number: str, text: str) -> None:
        raise HostError("the local host has no issues")

    async def state(self, pr: PullRequest) -> str:
        """Merged when the PR branch is already contained in the remote base (someone merged it outside the factory)."""
        data = json.loads(self._file(pr).read_text())
        if data.get("closed"):
            return "closed"
        base = data["base"]
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{base}:refs/heads/{base}")
        code, _, _ = await run(self.repo, "git", "merge-base", "--is-ancestor", data["branch"], base)
        return "merged" if code == 0 else "open"

    async def merge(self, pr: PullRequest) -> bool:
        data = json.loads(self._file(pr).read_text())
        code, _, _ = await run(self.repo, "git", "push", "-q", "origin", f"{data['branch']}:{data['base']}")
        if code != 0:
            return False
        await git(self.repo, "fetch", "-q", "origin", f"+refs/heads/{data['base']}:refs/heads/{data['base']}")
        return True
