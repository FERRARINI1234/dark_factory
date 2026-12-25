"""A factory created by 0.6 (Portuguese names) opens in 0.7 after one automatic, committed migration.

`tests/fixtures/factory_v06` was produced by the 0.6.0 spec-cycle test, plus a few hand-written files in the
0.6 format (a knowledge rule with relations, a pending request, a blocked task, held budget messages, idleness).
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin.history import read_history
from dark_factory.cli import app
from dark_factory.domain.models import SpecStatus, TaskStatus
from dark_factory.knowledge.graph import Knowledge
from dark_factory.store.factory_store import FactoryStore
from dark_factory.store.frontmatter_io import read_md, write_md
from dark_factory.store.migration import KEYS, MigrationError, migrate, needs_migration, open_factory
from dark_factory.telemetry.metrics import Metrics
from tests.support.git import commit_everything, git

FIXTURE = Path(__file__).parent.parent / "fixtures" / "factory_v06"
TEMPLATES = Path(__file__).parents[2] / "src" / "dark_factory" / "admin" / "roles"


@pytest.fixture
def old_factory(tmp_path: Path) -> Path:
    root = tmp_path / "old"
    shutil.copytree(FIXTURE, root)
    git(root, "init", "-q", "-b", "main")
    commit_everything(root, "0.6 factory")
    return root


def _keys(data: object) -> set[str]:
    if isinstance(data, dict):
        return set(data) | {k for v in data.values() for k in _keys(v)}
    if isinstance(data, list):
        return {k for v in data for k in _keys(v)}
    return set()


def test_open_factory_migrates_and_commits(old_factory: Path) -> None:
    store = open_factory(old_factory)

    assert git(old_factory, "log", "--format=%s", "-1").strip() == "migrate to 0.7 format"
    assert not git(old_factory, "status", "--porcelain")
    f = store.load_factory()
    assert (f.name, f.language, f.approval, f.isolation) == ("Teste", "pt-BR", "auto", "rules")
    assert f.prices_usd_per_mtok == {"modelo-x": {"input": 1.0, "output": 5.0}}
    assert f.supervisor == "aaaaaaaa-0000-0000-0000-000000000001" and f.reviewer is not None
    assert {a.name for a in store.list_agents()} == {"Sofia", "Diego", "Otto"}
    diego = store.get_agent("bbbbbbbb-0000-0000-0000-000000000002")
    assert (diego.title, diego.role, diego.manager) == ("Dev", "python-developer", f.supervisor)
    assert "## Learnings\n- O parser usa ruamel.yaml." in store.read_memory(diego.uuid)


def test_specs_tasks_and_requests_keep_their_state(old_factory: Path) -> None:
    store = open_factory(old_factory)

    spec = store.get_spec("SPEC-001")
    assert spec.status is SpecStatus.ARCHIVED and spec.pr.status == "merged" and spec.title == "Parser de YAML"
    tasks = {t.id: t for t in store.list_tasks("SPEC-001")}
    assert [tasks[t].status for t in ("T-01", "T-02", "T-03")] == [TaskStatus.DONE] * 3
    blocked = tasks["T-04"]
    assert (blocked.status, blocked.blocker, blocked.system, blocked.depends_on) == (
        TaskStatus.BLOCKED,
        "falta a biblioteca",
        "sync",
        ("T-03",),
    )
    assert "## Definition of done" in blocked.body
    [request] = store.pending_requests()
    assert (request.title, request.priority, request.source) == ("Exportar CSV", "high", "cli")


def test_knowledge_links_and_relations_move_with_the_folders(old_factory: Path) -> None:
    store = open_factory(old_factory)

    graph = Knowledge(store.root, (), "main").reload()
    rule = graph.nodes["business/rules/frete"]
    assert (rule.kind, rule.confidence) == ("rule", "inferred")
    assert ("applies_to", "business/entities/pedido") in {(r.kind, r.target) for r in rule.relations}
    assert "[[business/rules/frete]]" in store.read_map()
    meta, body = read_md(old_factory / "knowledge" / "history" / "spec-001.md")
    assert meta["kind"] == "spec" and "## How it went" in body


def test_runtime_history_and_metrics_read_the_migrated_files(old_factory: Path) -> None:
    store = open_factory(old_factory)

    history = read_history(store, "SPEC-001", datetime.now().astimezone())
    assert [c["task"] for c in history["commits"]] == ["T-01", "T-02", "T-03"]
    assert history["numbers"]["reviews"]["changes_requested"] == 1
    rows = {r["key"]: r for r in Metrics(store.runtime, store.list_agents()).compute()["agent"]}
    assert rows["Diego"]["completed"] == 3
    diego = "bbbbbbbb-0000-0000-0000-000000000002"
    state = json.loads((old_factory / ".runtime" / "sessions" / diego / "state.json").read_text())
    assert state["stuck"] is False


def test_no_old_key_is_left_in_the_files(old_factory: Path) -> None:
    open_factory(old_factory)

    found: set[str] = set()
    for path in old_factory.rglob("*"):
        if ".git" in path.parts or not path.is_file():
            continue
        if path.suffix == ".md":
            found |= _keys(read_md(path)[0])
        elif path.suffix == ".jsonl":
            found |= {k for line in path.read_text().splitlines() if line for k in _keys(json.loads(line))}
        elif path.suffix == ".json":
            found |= _keys(json.loads(path.read_text()))
    assert not found & set(KEYS)


def test_migration_is_idempotent(old_factory: Path) -> None:
    migrate(old_factory)
    head = git(old_factory, "rev-parse", "HEAD")

    assert not needs_migration(old_factory)
    assert not migrate(old_factory).changed
    assert git(old_factory, "rev-parse", "HEAD") == head


def test_dry_run_changes_nothing(old_factory: Path) -> None:
    report = migrate(old_factory, dry_run=True)

    assert "personas -> agents" in report.moved and "FACTORY.md" in report.rewritten
    assert (old_factory / "personas").is_dir() and not (old_factory / "agents").exists()
    assert not git(old_factory, "status", "--porcelain")


def test_uncommitted_changes_stop_the_migration(old_factory: Path) -> None:
    (old_factory / "FACTORY.md").write_text((old_factory / "FACTORY.md").read_text() + "\nedited\n")

    with pytest.raises(MigrationError, match="uncommitted changes"):
        migrate(old_factory)
    assert (old_factory / "personas").is_dir()


def test_folders_from_before_the_knowledge_base_move_into_it(old_factory: Path) -> None:
    for folder, file, text in [
        ("adr", "ADR-0001-uv.md", "---\nnumero: 1\n---\n# Use uv\n"),
        ("notes", "2026-01-01-note.md", "# Note\n"),
        ("knowledgebase", "testing.md", "# Testing\n"),
    ]:
        (old_factory / folder).mkdir()
        (old_factory / folder / file).write_text(text)
    commit_everything(old_factory, "older layout")

    open_factory(old_factory)

    assert not any((old_factory / f).exists() for f in ("adr", "notes", "knowledgebase"))
    meta, _ = read_md(old_factory / "knowledge" / "architecture" / "decisions" / "ADR-0001-uv.md")
    assert meta["kind"] == "decision" and meta["number"] == 1
    assert (old_factory / "knowledge" / "notes" / "testing.md").exists()


def test_old_skills_and_commands_are_replaced(old_factory: Path, home: Path) -> None:
    claude = home / ".claude"
    (claude / "commands").mkdir(parents=True)
    (claude / "commands" / "df-demanda.md").write_text("old")
    (claude / "skills" / "dark-factory-operar").mkdir(parents=True)

    report = migrate(old_factory)

    assert report.connections == [str(claude)]
    assert not (claude / "commands" / "df-demanda.md").exists() and (claude / "commands" / "df-request.md").exists()
    assert (claude / "skills" / "dark-factory-operate" / "SKILL.md").exists()


def test_migrate_command(old_factory: Path) -> None:
    dry = CliRunner().invoke(app, ["migrate", "-f", str(old_factory), "--dry-run"])
    assert dry.exit_code == 0 and "personas -> agents" in dry.output and "Dry run" in dry.output

    done = CliRunner().invoke(app, ["migrate", "-f", str(old_factory)])
    assert done.exit_code == 0 and "migrated" in done.output

    again = CliRunner().invoke(app, ["migrate", "-f", str(old_factory)])
    assert again.exit_code == 0 and "Nothing to migrate" in again.output


def test_untouched_role_templates_become_the_english_ones(old_factory: Path) -> None:
    report = migrate(old_factory)
    store = FactoryStore(old_factory)

    reviewer = (old_factory / "roles" / "reviewer.md").read_text()
    assert (
        reviewer == (TEMPLATES / "reviewer.md").read_text() and not (old_factory / "roles" / "revisor-pr.md").exists()
    )
    assert store.get_agent("cccccccc-0000-0000-0000-000000000003").role == "reviewer"
    assert "Prefira funções pequenas." in (old_factory / "roles" / "dev.md").read_text()
    assert report.notices == ["roles/dev.md was edited by hand: its text stays as it was; review the tool names"]


def test_a_project_install_in_the_target_repo_is_reported_and_left_alone(old_factory: Path, tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / ".claude" / "commands").mkdir(parents=True)
    (project / ".claude" / "commands" / "df-demanda.md").write_text("old")
    meta, body = read_md(old_factory / "FACTORY.md")
    write_md(old_factory / "FACTORY.md", {**meta, "repo_alvo": str(project)}, body)
    commit_everything(old_factory, "target repo with a project install")

    report = migrate(old_factory, home=tmp_path / "home")

    assert f"run dark-factory connect claude --project {project}" in " ".join(report.notices)
    assert (project / ".claude" / "commands" / "df-demanda.md").exists()
