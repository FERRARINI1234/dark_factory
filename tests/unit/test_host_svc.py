"""PR hosts (GitHub, Azure DevOps, local): URL parsing and how the factory picks the host."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Factory, PullRequest
from dark_factory.host_svc import choose_host
from dark_factory.host_svc.azure_devops import AzureDevOpsHost, azure_parts
from dark_factory.host_svc.base import HostError, InvalidIssue, issue_number, pr_number
from dark_factory.host_svc.github import GitHubHost, repo_github


@pytest.mark.parametrize("url", ["https://github.com/acme/app.git", "git@github.com:acme/app"])
def test_repo_github_extracts_owner_and_name_from_https_and_ssh(url: str) -> None:
    assert repo_github(url) == "acme/app"


@pytest.mark.parametrize(
    "url", ["https://dev.azure.com/org/Proj/_git/repo", "https://org.visualstudio.com/Proj/_git/repo.git"]
)
def test_azure_parts_extracts_organization_project_and_repo_from_both_formats(url: str) -> None:
    assert azure_parts(url) == ("org", "Proj", "repo")


def test_pr_number_comes_from_the_end_of_the_url() -> None:
    assert pr_number("https://github.com/acme/app/pull/42") == "42"


def test_pr_number_without_a_number_is_an_error() -> None:
    with pytest.raises(HostError):
        pr_number("no number")


@pytest.mark.parametrize(
    ("url", "host", "expected"),
    [
        ("https://github.com/acme/app", "auto", "github"),
        ("https://dev.azure.com/o/p/_git/r", "auto", "azure_devops"),
        ("/srv/repos/app.git", "auto", "local"),
        ("https://github.com/acme/app", "local", "local"),
    ],
)
def test_choose_host_by_url_or_by_forced_host(tmp_path: Path, url: str, host: str, expected: str) -> None:
    factory = replace(Factory(root=tmp_path, name="t", target_repo=url), host=host)
    assert choose_host(factory).name == expected


@pytest.mark.parametrize(
    ("output", "state"), [('"completed"\n', "merged"), ('"abandoned"', "closed"), ('"active"', "open")]
)
async def test_azure_pr_state_reads_the_az_json(
    output: str, state: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def az(cwd: Path, *args: str) -> tuple[int, str, str]:
        assert "--output" in args and "-o" not in args
        return 0, output, ""

    monkeypatch.setattr("dark_factory.host_svc.azure_devops.run", az)
    host = AzureDevOpsHost("https://dev.azure.com/org/Proj/_git/repo", tmp_path)
    pr = PullRequest(url="https://dev.azure.com/org/Proj/_git/repo/pullrequest/7", status="open")
    assert await host.state(pr) == state


@pytest.mark.parametrize(("value", "number"), [("#12", "12"), (" 7 ", "7"), ("", None), (None, None)])
def test_issue_number_accepts_only_digits(value: str | None, number: str | None) -> None:
    assert issue_number(value) == number


@pytest.mark.parametrize("value", ["5\n\nCloses #1", "--repo x", "abc", "1" * 10])
def test_issue_number_refuses_everything_else(value: str) -> None:
    with pytest.raises(InvalidIssue):
        issue_number(value)


@pytest.mark.parametrize(("output", "sha"), [('"abc123"\n', "abc123"), ("null", None), ("", None)])
async def test_azure_merge_commit_reads_the_last_merge_commit(
    output: str, sha: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def az(cwd: Path, *args: str) -> tuple[int, str, str]:
        assert "lastMergeCommit.commitId" in args
        return 0, output, ""

    monkeypatch.setattr("dark_factory.host_svc.azure_devops.run", az)
    host = AzureDevOpsHost("https://dev.azure.com/org/Proj/_git/repo", tmp_path)
    pr = PullRequest(url="https://dev.azure.com/org/Proj/_git/repo/pullrequest/7", status="merged")
    assert await host.merge_commit(pr) == sha


@pytest.mark.parametrize(("output", "sha"), [("abc123\n", "abc123"), ("\n", None)])
async def test_github_merge_commit_reads_the_pr_merge_commit(
    output: str, sha: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def gh(cwd: Path, *args: str) -> tuple[int, str, str]:
        assert "mergeCommit" in args
        return 0, output, ""

    monkeypatch.setattr("dark_factory.host_svc.github.run", gh)
    host = GitHubHost("https://github.com/acme/app", tmp_path)
    assert await host.merge_commit(PullRequest(url="https://github.com/acme/app/pull/3", status="merged")) == sha
