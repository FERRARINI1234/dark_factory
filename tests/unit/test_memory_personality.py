"""Personal memory in four sections, consolidation, and the agent's personality in AGENT.md and in the prompt."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Factory
from dark_factory.store.factory_store import MEMORY_SECTIONS, FactoryStore
from dark_factory.store.frontmatter_io import write_md
from tests.support.team import agent

UUID = "7f3c9a1e-0000-0000-0000-000000000009"


@pytest.fixture
def store(tmp_path: Path) -> FactoryStore:
    store = FactoryStore.create(Factory(root=tmp_path / "fac", name="Test", target_repo="/tmp/df/target.git"))
    store.save_agent(agent("Bia", UUID, title="Dev"))
    return store


def test_new_memory_starts_with_the_four_sections(store: FactoryStore) -> None:
    memory = store.read_memory(UUID)
    assert [ln.removeprefix("## ") for ln in memory.splitlines() if ln.startswith("## ")] == list(MEMORY_SECTIONS)
    assert MEMORY_SECTIONS == ("About the project", "Owner preferences", "Learnings", "Mistakes to avoid")


def test_learning_goes_into_the_requested_section_and_stays_there(store: FactoryStore) -> None:
    store.append_memory(UUID, "Run the tests with uv.", "Learnings")
    store.append_memory(UUID, "The owner prefers small PRs.", "Owner preferences")
    store.append_memory(UUID, "Do not use rebase --abort.", "Mistakes to avoid")
    sections = store.read_memory(UUID).split("## ")
    assert "The owner prefers small PRs." in next(s for s in sections if s.startswith("Owner preferences"))
    assert "Do not use rebase --abort." in next(s for s in sections if s.startswith("Mistakes to avoid"))
    assert "Run the tests with uv." in next(s for s in sections if s.startswith("Learnings"))
    with pytest.raises(ValueError, match="does not exist"):
        store.append_memory(UUID, "x", "Gossip")


def test_old_memory_with_only_learnings_gets_the_missing_section(store: FactoryStore) -> None:
    folder = next((store.root / "agents").glob(f"{UUID}-*"))
    write_md(folder / "MEMORY.md", {"agent": UUID}, "## Learnings\n- (2026-01-01) old\n")
    store.append_memory(UUID, "new mistake", "Mistakes to avoid")
    memory = store.read_memory(UUID)
    assert "old" in memory and memory.index("## Learnings") < memory.index("## Mistakes to avoid")


def test_rewriting_the_memory_keeps_the_sections_even_if_missing(store: FactoryStore) -> None:
    lines = store.rewrite_memory(UUID, "## Learnings\n- only the essentials\n")
    memory = store.read_memory(UUID)
    assert all(f"## {s}" in memory for s in MEMORY_SECTIONS) and "only the essentials" in memory
    assert lines == len(memory.splitlines())


def test_completed_tasks_history_starts_with_its_heading(store: FactoryStore) -> None:
    folder = next((store.root / "agents").glob(f"{UUID}-*"))
    store.append_history(UUID, "SPEC-001/T-01 Parser")
    assert (folder / "TASKS.md").read_text().split("---", 2)[2].strip() == "## Completed tasks\n- SPEC-001/T-01 Parser"


def test_personality_goes_into_agent_md_and_reads_back(store: FactoryStore) -> None:
    a = replace(store.get_agent(UUID), about="Direct.", personality="Tone: direct.\nValues: simplicity.")
    folder = store.save_agent(a)
    text = (folder / "AGENT.md").read_text()
    assert "## About\nDirect." in text and "## Title\nDev" in text
    assert "## Personality\nTone: direct." in text
    assert store.get_agent(UUID).personality == "Tone: direct.\nValues: simplicity."
    store.save_agent(replace(a, personality=""))
    assert "## Personality" not in (folder / "AGENT.md").read_text()
