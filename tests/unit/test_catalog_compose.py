"""Role catalog (.md files with front matter) and the context composed for each session."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dark_factory.catalog.roles import Catalog, RoleNotFound
from dark_factory.domain.models import Agent, Factory, Provider, RoleCatalog
from dark_factory.prompting.compose import SessionContext, compose_context, factory_rules

ROLE = "---\nname: python-developer\ndescription: Python dev\n---\n# Python Developer\nWrite tests.\n"


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    """External catalog with one valid role and one file without front matter, plus an empty factory folder."""
    external = tmp_path / "roles" / "code"
    external.mkdir(parents=True)
    (external / "python-developer.md").write_text(ROLE)
    (external / "no-frontmatter.md").write_text("# nothing\n")
    (tmp_path / "fac" / "roles").mkdir(parents=True)
    fac = Factory(
        root=tmp_path / "fac",
        name="t",
        target_repo="x",
        role_catalogs=(RoleCatalog(Provider.CLAUDE, str(tmp_path / "roles")),),
    )
    return Catalog(fac)


def _agent(name: str, role: str = "python-developer", **kw: Any) -> Agent:
    return Agent(uuid=f"u-{name}", name=name, title="Dev", provider=Provider.CLAUDE, model="m", role=role, **kw)


def test_lists_only_files_with_a_name_in_the_front_matter_plus_the_built_in_ones(catalog: Catalog) -> None:
    roles = {a.name: a.source for a in catalog.list_all()}
    assert roles == {"python-developer": roles["python-developer"], "librarian": "built-in (Dark Factory)"}


def test_resolves_a_catalog_role_by_name(catalog: Catalog) -> None:
    assert catalog.resolver("python-developer").description == "Python dev"


def test_resolves_a_standalone_role_by_file_path(catalog: Catalog, tmp_path: Path) -> None:
    standalone = tmp_path / "standalone.md"
    standalone.write_text("---\nname: standalone\n---\nbody\n")
    assert catalog.resolver(str(standalone)).name == "standalone"


def test_resolving_a_missing_role_is_an_error(catalog: Catalog) -> None:
    with pytest.raises(RoleNotFound):
        catalog.resolver("missing")


def test_used_by_lists_the_agents_with_that_role(catalog: Catalog) -> None:
    role = catalog.resolver("python-developer")
    agents = [_agent("Diego"), _agent("Rafa"), _agent("Lia", "tdd")]
    assert [p.name for p in Catalog.used_by(role, agents)] == ["Diego", "Rafa"]


def test_duplicate_creates_a_copy_in_the_factory_folder_without_touching_the_original(catalog: Catalog) -> None:
    role = catalog.resolver("python-developer")
    copy = catalog.duplicate(role, "Diego")
    assert copy.name == "python-developer-diego"
    assert copy.path.parent == catalog.factory_folder
    assert "Write tests." in copy.body
    assert catalog.resolver("python-developer").path != copy.path


def test_save_text_edits_the_original_file(catalog: Catalog) -> None:
    role = catalog.resolver("python-developer")
    catalog.save_text(role, ROLE.replace("Write tests.", "Use frozen dataclasses."))
    assert "frozen dataclasses" in catalog.resolver("python-developer").body


def test_session_context_gathers_agent_manager_role_memory_and_handoff(catalog: Catalog) -> None:
    diego = _agent("Diego", about="Direct.", skills=("python",))
    sofia = _agent("Sofia")
    text = compose_context(
        SessionContext(
            agent=diego,
            role=catalog.resolver("python-developer"),
            memory="## Learnings\n- The repo uses uv.",
            manager=sofia,
            reports=(),
            handoff="Parser done; tests are missing.",
        )
    )
    for excerpt in (
        "Dark Factory",
        "You are **Diego**",
        "Manager: Sofia",
        "# Your role: python-developer",
        "Write tests.",
        "# Your memory",
        "The repo uses uv.",
        "tests are missing",
    ):
        assert excerpt in text


def _context(catalog: Catalog, agent: Agent, map_data: str = "") -> str:
    return compose_context(
        SessionContext(
            agent=agent,
            role=catalog.resolver("python-developer"),
            memory="",
            manager=None,
            reports=(),
            map_data=map_data,
        )
    )


def test_context_carries_the_knowledge_map_and_the_rule_to_consult_it(catalog: Catalog) -> None:
    text = _context(catalog, _agent("Diego"), "# Map\n\n- [[business/MAP]] sales and shipping")
    assert "# Knowledge map" in text and "sales and shipping" in text
    assert "knowledge_context" in text
    assert "(still empty" in _context(catalog, _agent("Diego"))


def test_map_that_is_too_big_is_cut_with_a_notice(catalog: Catalog) -> None:
    lines = "\n".join(f"- [[note-{i}]] map line" for i in range(1000))
    text = _context(catalog, _agent("Diego"), lines)
    assert "map truncated" in text and "note-999" not in text


def test_built_in_skill_goes_in_whole_only_for_whoever_has_it(catalog: Catalog) -> None:
    curator = _context(catalog, _agent("Bia", skills=("knowledge-curate", "python")))
    assert "## Skill: knowledge-curate" in curator
    assert "## Skill: knowledge-curate" not in _context(catalog, _agent("Diego"))


def test_team_section_names_the_manager_the_reports_and_the_hiring_limit(catalog: Catalog) -> None:
    top = _agent("Sofia", can_hire=True, max_reports=3)
    text = compose_context(
        SessionContext(
            agent=top,
            role=catalog.resolver("python-developer"),
            memory="",
            manager=None,
            reports=(_agent("Diego"),),
        )
    )
    assert "- Manager: none: you are at the top (Supervisor)" in text
    assert "- Reports: Diego (Dev)" in text
    assert "You can hire new agents (at most 3 reports)." in text
    assert "You cannot hire new agents." in _context(catalog, _agent("Diego"))


def test_librarian_is_built_in_and_cites_its_skills(catalog: Catalog) -> None:
    role = catalog.resolver("librarian")
    assert "knowledge-map-code" in role.body and "knowledge-curate" in role.body


@pytest.mark.parametrize(
    ("code", "name"), [("pt-BR", "Brazilian Portuguese"), ("en", "English"), ("es-AR", "Spanish"), ("de", "de")]
)
def test_rules_ask_for_the_factory_language(code: str, name: str) -> None:
    assert f"every message in {name}." in factory_rules(code)
