"""Knowledge: the target repository docs come in as the `repo:` region, read from the base branch of the bare clone."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dark_factory.knowledge.graph import Knowledge
from tests.support.git import commit_all, git
from tests.support.knowledge import note


def _target_with_docs(tmp_path: Path, remote_repo: Path) -> Path:
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(remote_repo), str(clone))
    (clone / "docs").mkdir()
    (clone / "CLAUDE.md").write_text("# Conventions\n\nUse snake_case.\n")
    commit_all(clone, "docs/architecture.md", "# Architecture\n\nAPI and worker.\n", "docs")
    git(clone, "push", "-q", "origin", "main")
    fac = tmp_path / "fac"
    git(tmp_path, "clone", "-q", "--bare", str(remote_repo), str(fac / "repo"))
    return fac


def test_target_repository_docs_come_in_as_a_read_only_region(tmp_path: Path, remote_repo: Path) -> None:
    fac = _target_with_docs(tmp_path, remote_repo)
    note(fac, "architecture/components/api", "Described in [[repo:docs/architecture]].", kind="component")

    g = Knowledge(fac).reload()

    assert {"repo:CLAUDE", "repo:docs/architecture"} <= set(g.nodes)
    assert "repo:app.py" not in g.nodes and "repo:pyproject.toml" not in g.nodes
    assert g.nodes["repo:CLAUDE"].read_only
    assert [a.source for a in g.incoming["repo:docs/architecture"]] == ["architecture/components/api"]


def test_without_a_target_clone_knowledge_works_without_the_repo_region(tmp_path: Path) -> None:
    fac = tmp_path / "fac"
    note(fac, "a", "# A")
    assert set(Knowledge(fac).reload().nodes) == {"a"}


def test_lint_flags_a_note_whose_source_changed_after_it(tmp_path: Path, remote_repo: Path) -> None:
    from dark_factory.knowledge.lint import check

    fac = _target_with_docs(tmp_path, remote_repo)
    note(
        fac,
        "architecture/components/api",
        "# API",
        kind="component",
        description="A API.",
        sources=("repo:docs/architecture.md",),
        updated_at="2000-01-01",
    )
    note(
        fac,
        "architecture/components/worker",
        "# W",
        kind="component",
        description="W.",
        sources=("repo:docs/architecture.md",),
        updated_at="2999-01-01",
    )
    r = check(Knowledge(fac).reload(), fac / "repo")
    assert len(r.expired) == 1 and r.expired[0].startswith(
        "`architecture/components/api`: docs/architecture.md changed"
    )


def test_map_code_runs_graphify_on_the_target_base_branch(
    tmp_path: Path, remote_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import stat

    from dark_factory.knowledge.graphify import map_code

    fac = _target_with_docs(tmp_path, remote_repo)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "graphify"
    graph = {"nodes": [{"id": "app", "label": "app.py", "file_type": "code", "source_file": "app.py"}], "links": []}
    fake.write_text(
        "#!/bin/sh\n"
        "# extract <target> --code-only --out <output>: checks the target is the exported base and writes graph.json\n"
        'test -f "$2/app.py" || exit 3\n'
        'mkdir -p "$5/graphify-out"\n'
        f"echo '{json.dumps(graph)}' > \"$5/graphify-out/graph.json\"\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")

    r = map_code(fac, "main")

    assert r.created_items == 1 and Knowledge(fac).reload().nodes["code/app"].kind == "module"


def test_without_graphify_the_refusal_explains_the_native_way(
    tmp_path: Path, remote_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dark_factory.knowledge.graphify import GraphifyUnavailable, map_code

    fac = _target_with_docs(tmp_path, remote_repo)
    monkeypatch.setattr("dark_factory.knowledge.graphify.shutil.which", lambda _: None)
    with pytest.raises(GraphifyUnavailable, match="knowledge-map-code"):
        map_code(fac, "main")
