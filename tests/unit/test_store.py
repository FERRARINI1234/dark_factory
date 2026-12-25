"""FactoryStore: the factory state in `.md` files versioned in a git repository of its own."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dark_factory.domain.models import (
    Agent,
    Checks,
    Factory,
    Request,
    Spec,
    SpecStatus,
    Task,
    TaskStatus,
)
from dark_factory.domain.states import InvalidTransition
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NotFound, now
from tests.support.team import agent


@pytest.fixture
def store(tmp_path: Path) -> FactoryStore:
    """Empty factory (no agents, no cloned repository)."""
    return FactoryStore.create(Factory(root=tmp_path / "fac", name="Test", target_repo="/tmp/df/target.git"))


UUID_DIEGO = "7f3c9a1e-0000-0000-0000-000000000001"


def _agent(**fields: Any) -> Agent:
    return agent("Diego", UUID_DIEGO, title="Data Engineer", skills=("python",), about="Direct.", **fields)


def _spec(store: FactoryStore) -> Spec:
    spec_id = store.next_spec_id()
    spec = Spec(
        id=spec_id,
        title="Factory core",
        status=SpecStatus.IN_PROGRESS,
        supervisor=None,
        owner=None,
        created_at=now(),
        folder=FactoryStore.folder_for_spec(spec_id, "Factory core"),
        body="## Request\nx\n",
    )
    store.save_spec(spec)
    return spec


def test_create_factory_makes_the_folders_and_a_git_that_ignores_repo_and_runtime(store: FactoryStore) -> None:
    root = store.root
    assert (root / ".git").is_dir()
    assert (root / ".gitignore").read_text() == "repo/\nworktrees/\n.runtime/\n"
    for folder in ("agents", "specs", "knowledge", "requests/inbox", "roles"):
        assert (root / folder).is_dir()
    assert "kind: map" in (root / "knowledge" / "MAP.md").read_text()
    assert store.load_factory().name == "Test"


def test_agent_is_saved_in_its_own_folder_with_three_files_and_reads_back_equal(store: FactoryStore) -> None:
    folder = store.save_agent(_agent())
    assert folder.name == "7f3c9a1e-0000-0000-0000-000000000001-diego"
    assert {p.name for p in folder.iterdir()} == {"AGENT.md", "MEMORY.md", "TASKS.md"}
    assert store.get_agent(_agent().uuid) == _agent()


def test_editing_an_agent_keeps_the_memory(store: FactoryStore) -> None:
    store.save_agent(_agent())
    store.append_memory(_agent().uuid, "The repo uses uv.")
    store.save_agent(_agent(model="claude-sonnet-5-6"))
    assert store.get_agent(_agent().uuid).model == "claude-sonnet-5-6"
    assert "The repo uses uv." in store.read_memory(_agent().uuid)


def test_getting_a_missing_agent_raises_not_found(store: FactoryStore) -> None:
    with pytest.raises(NotFound):
        store.get_agent("missing")


def test_spec_ids_are_sequential(store: FactoryStore) -> None:
    assert _spec(store).id == "SPEC-001"
    assert _spec(store).id == "SPEC-002"


def test_task_status_is_the_folder_the_task_lives_in(store: FactoryStore) -> None:
    """`specs/<spec>/tasks/<status>/T-NN-*.md`: changing the status moves the file."""
    spec = _spec(store)
    task = Task(id=store.next_task_id(spec.id), spec=spec.id, title="Parser", status=TaskStatus.TODO)
    store.save_task(task)
    base = store.root / "specs" / spec.folder / "tasks"
    assert len(list((base / "todo").glob("T-01-*.md"))) == 1

    store.save_task(replace(task, status=TaskStatus.DOING))
    assert not list((base / "todo").glob("T-01-*.md"))
    assert store.get_task(spec.id, "T-01").status is TaskStatus.DOING


def test_blocked_task_lives_in_the_blocked_folder(store: FactoryStore) -> None:
    spec = _spec(store)
    task = Task(id="T-01", spec=spec.id, title="Parser", status=TaskStatus.DOING)
    store.save_task(task)
    store.save_task(replace(task, status=TaskStatus.BLOCKED, blocker="no access"))
    base = store.root / "specs" / spec.folder / "tasks"
    assert len(list((base / "blocked").glob("T-01-*.md"))) == 1
    assert store.get_task(spec.id, "T-01").blocker == "no access"


def test_task_moves_to_done_only_with_a_commit(store: FactoryStore) -> None:
    spec = _spec(store)
    task = Task(id="T-01", spec=spec.id, title="Parser", status=TaskStatus.DOING)
    store.save_task(task)
    with pytest.raises(InvalidTransition):
        store.save_task(replace(task, status=TaskStatus.DONE))
    store.save_task(replace(task, status=TaskStatus.DONE, commit="abc123"))
    assert store.get_task(spec.id, "T-01").commit == "abc123"


def test_adrs_are_numbered_in_sequence(store: FactoryStore) -> None:
    assert store.write_adr("Files instead of a database", "c", "d", "e").name.startswith("ADR-0001-")
    assert store.write_adr("Another", "c", "d", "e").name.startswith("ADR-0002-")


def test_spec_note_carries_the_spec_id_in_its_name(store: FactoryStore) -> None:
    note = store.write_note("agy without usage", "text", spec="SPEC-001")
    assert "spec-001" in note.name


def test_knowledge_promoted_on_the_same_topic_piles_up_in_the_same_file(store: FactoryStore) -> None:
    kb = store.promote_knowledge("pyproject merge", "keep the highest version", "Sofia")
    other = store.promote_knowledge("pyproject merge", "bump minor on a feature", "Diego")
    assert other == kb
    assert kb.read_text().count("- ") >= 2


def test_accepted_request_leaves_the_inbox_and_goes_to_accepted(store: FactoryStore) -> None:
    r = store.submit_request(
        Request(file="", title="Export trace", text="as JSON", source="terminal", created_at=now())
    )
    assert r.file.startswith("requests/inbox/")
    assert [p.title for p in store.pending_requests()] == ["Export trace"]
    store.accept_request(replace(r, spec="SPEC-001"))
    assert store.pending_requests() == []
    assert len(list((store.root / "requests" / "accepted").glob("*.md"))) == 1


def test_commit_happens_only_when_something_changed(store: FactoryStore) -> None:
    store.save_agent(_agent())
    assert store.commit("agent: Diego") is True
    assert store.commit("nothing changed") is False


def test_registering_the_same_factory_twice_keeps_one(tmp_path: Path) -> None:
    assert registry.load().factories == ()
    registry.register_factory(tmp_path / "fac")
    registry.register_factory(tmp_path / "fac")
    assert registry.load().factories == ((tmp_path / "fac").resolve(),)


def test_checks_follow_the_committed_factory_md_not_a_hand_edit(store: FactoryStore) -> None:
    """An agent with a shell cannot change the checks by editing FACTORY.md: `commit` only takes the file when it
    was written by `save_factory`, and the hand edit shows up in `factory_changed_outside`."""
    store.save_factory(replace(store.load_factory(), checks=Checks("true")))
    store.commit("checks")
    factory_md = store.root / "FACTORY.md"
    factory_md.write_text(factory_md.read_text().replace("command: 'true'", "command: 'false'"))
    assert "command: 'false'" in factory_md.read_text()
    store.commit("something else")
    assert store.load_committed_factory().checks == Checks("true")
    assert store.factory_changed_outside()
