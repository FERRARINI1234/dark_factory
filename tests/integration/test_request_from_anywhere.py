"""Requests from anywhere: which factory they go to, a new project from scratch and the issue the PR closes."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.host_svc.base import Issue, cited_issue
from dark_factory.orchestrator.intake import Intake
from dark_factory.store.factory_store import FactoryStore
from tests.support.bench import Bench
from tests.support.doubles import FakeHost
from tests.support.projects import factory_quickstart, without_provider_clis


@pytest.fixture(autouse=True)
def no_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    without_provider_clis(monkeypatch, home)


def _factory(tmp_path: Path, name: str) -> FactoryStore:
    return asyncio.run(factory_quickstart(tmp_path, name))


def _requests(store: FactoryStore) -> list[str]:
    return [f"{r.title}\n\n{r.text}" for r in store.pending_requests()]


@pytest.fixture
def submit_request(monkeypatch: pytest.MonkeyPatch) -> Callable[..., str]:
    """`dark-factory request ARGS` run from inside `folder`; returns the output."""

    def _submit_request(folder: Path, *args: str, entry: str | None = None) -> str:
        monkeypatch.chdir(folder)
        r = CliRunner().invoke(app, ["request", *args], input=entry)
        assert r.exit_code == 0, r.output
        return r.output

    return _submit_request


def test_goes_to_the_only_factory_when_there_is_one(tmp_path: Path, submit_request: Callable[..., str]) -> None:
    alfa = _factory(tmp_path, "Alfa")
    output = submit_request(tmp_path, "Add CSV export")
    assert "Alfa" in output and "Add CSV export" in _requests(alfa)[0]


def test_goes_to_the_factory_named_in_the_text(tmp_path: Path, submit_request: Callable[..., str]) -> None:
    alfa, beta = _factory(tmp_path, "Alfa"), _factory(tmp_path, "Beta")
    submit_request(tmp_path, "In Beta, fix the login")
    assert len(_requests(beta)) == 1 and not _requests(alfa)


def test_goes_to_the_factory_of_the_current_repository_or_folder(
    tmp_path: Path, submit_request: Callable[..., str]
) -> None:
    alfa, beta = _factory(tmp_path, "Alfa"), _factory(tmp_path, "Beta")
    submit_request(Path(alfa.load_factory().target_repo), "Fix the shipping calculation")
    submit_request(beta.root, "Improve the error messages")
    assert len(_requests(alfa)) == 1 and len(_requests(beta)) == 1


def test_from_inside_an_agent_worktree_goes_to_the_owning_factory(
    tmp_path: Path, submit_request: Callable[..., str]
) -> None:
    alfa, beta = _factory(tmp_path, "Alfa"), _factory(tmp_path, "Beta")
    worktree = alfa.root / "worktrees" / "diego-1" / "spec-001"
    worktree.mkdir(parents=True)
    submit_request(worktree, "Adjust the report layout")
    assert len(_requests(alfa)) == 1 and not _requests(beta)


def test_the_named_factory_wins_over_the_current_folder(tmp_path: Path, submit_request: Callable[..., str]) -> None:
    alfa, beta = _factory(tmp_path, "Alfa"), _factory(tmp_path, "Beta")
    submit_request(alfa.root, "In Beta, fix the login")
    assert len(_requests(beta)) == 1 and not _requests(alfa)


def test_when_in_doubt_asks_listing_the_factories(tmp_path: Path, submit_request: Callable[..., str]) -> None:
    _factory(tmp_path, "Alfa")
    beta = _factory(tmp_path, "Beta")
    output = submit_request(tmp_path, "Review the README", entry="2\n")
    assert "1. Alfa" in output and "2. Beta" in output and len(_requests(beta)) == 1


def test_new_project_creates_the_repository_the_factory_and_the_request(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, submit_request: Callable[..., str]
) -> None:
    folder = tmp_path / "shop"
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@t")
    output = submit_request(
        tmp_path, "Create a product registration screen", "--new-project", "Shop", "--project-folder", str(folder)
    )

    log = subprocess.run(["git", "-C", str(folder), "log", "--format=%s"], capture_output=True, text=True).stdout
    assert log.strip() == "chore: initialize the repository" and (folder / ".gitignore").exists()
    factory = FactoryStore(home / "factories" / "shop")
    assert factory.load_factory().target_repo == str(folder)
    assert "Create a product registration screen" in _requests(factory)[0]
    assert "dark-factory serve -f" in output


def test_cited_issue_goes_into_the_request_with_text_and_link(
    tmp_path: Path, submit_request: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    alfa = _factory(tmp_path, "Alfa")
    issue = Issue("12", "Login fails with an uppercase email", "Steps: ...", "https://github.com/o/r/issues/12")
    monkeypatch.setattr("dark_factory.host_svc.choose_host", lambda _f: FakeHost(issues={"12": issue}))

    output = submit_request(tmp_path, "#12")

    request = alfa.pending_requests()[0]
    assert request.issue == "12" and request.title == "Login fails with an uppercase email"
    assert "https://github.com/o/r/issues/12" in request.text and "Steps: ..." in request.text
    assert "issue 12" in output


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("see https://github.com/o/r/issues/34 please", "34"),
        ("https://dev.azure.com/org/proj/_workitems/edit/567", "567"),
        ("as per AB#89", "89"),
        ("fix #7 today", "7"),
        ("color &#35; and /path#3 are not issues", None),
    ],
)
def test_recognized_issue_references(text: str, number: str | None) -> None:
    assert cited_issue(text) == number


async def test_issue_spec_opens_the_pr_that_closes_it_and_comments_on_the_issue(bench: Bench) -> None:
    b = bench
    host = FakeHost(real=b.flow.host)
    b.flow.host = host
    b.f.create_spec(b.sofia, "Login", "request", "goal", "done", issue="#12")
    s = b.store.list_specs()[-1].id
    assert b.store.get_spec(s).issue == "12"

    await b.run(s, b.task(s, "A"), "a.py", "a = 1\n")

    assert [p.issue for p in host.asks] == ["12"]
    assert host.comments and host.comments[0][0] == "12" and s in host.comments[0][1]


def test_intake_asks_the_supervisor_to_pass_the_issue_when_creating_the_spec(bench: Bench) -> None:
    from dark_factory.admin.service import AdminService

    AdminService(bench.store).submit_request("Login", "failure", source="cli", issue="12")
    Intake(bench.store, bench.mail).deliver_pending()
    assert 'issue="12"' in bench.mail.messages[-1].text
