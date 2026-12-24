"""Cérebro: a documentação do repositório alvo entra como região `repo:`, lida da branch base do clone bare."""

from __future__ import annotations

from pathlib import Path

from dark_factory.brain.grafo import Cerebro
from tests.support.cerebro import nota
from tests.support.git import commitar, git


def _alvo_com_docs(tmp_path: Path, repo_remoto: Path) -> Path:
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(repo_remoto), str(clone))
    (clone / "docs").mkdir()
    (clone / "CLAUDE.md").write_text("# Convenções\n\nUse snake_case.\n")
    commitar(clone, "docs/arquitetura.md", "# Arquitetura\n\nAPI e worker.\n", "docs")
    git(clone, "push", "-q", "origin", "main")
    fab = tmp_path / "fab"
    git(tmp_path, "clone", "-q", "--bare", str(repo_remoto), str(fab / "repo"))
    return fab


def test_docs_do_repositorio_alvo_entram_como_regiao_so_leitura(tmp_path: Path, repo_remoto: Path) -> None:
    fab = _alvo_com_docs(tmp_path, repo_remoto)
    nota(fab, "arquitetura/componentes/api", "Descrita em [[repo:docs/arquitetura]].", tipo="componente")

    g = Cerebro(fab).recarregar()

    assert {"repo:CLAUDE", "repo:docs/arquitetura"} <= set(g.nos)
    assert "repo:app.py" not in g.nos and "repo:pyproject.toml" not in g.nos
    assert g.nos["repo:CLAUDE"].somente_leitura
    assert [a.origem for a in g.entrada["repo:docs/arquitetura"]] == ["arquitetura/componentes/api"]


def test_sem_clone_do_alvo_o_cerebro_funciona_sem_a_regiao_repo(tmp_path: Path) -> None:
    fab = tmp_path / "fab"
    nota(fab, "a", "# A")
    assert set(Cerebro(fab).recarregar().nos) == {"a"}


def test_lint_aponta_nota_cuja_fonte_mudou_depois_dela(tmp_path: Path, repo_remoto: Path) -> None:
    from dark_factory.brain.lint import verificar

    fab = _alvo_com_docs(tmp_path, repo_remoto)
    nota(
        fab,
        "arquitetura/componentes/api",
        "# API",
        tipo="componente",
        descricao="A API.",
        fontes=("repo:docs/arquitetura.md",),
        atualizado_em="2000-01-01",
    )
    nota(
        fab,
        "arquitetura/componentes/worker",
        "# W",
        tipo="componente",
        descricao="W.",
        fontes=("repo:docs/arquitetura.md",),
        atualizado_em="2999-01-01",
    )
    r = verificar(Cerebro(fab).recarregar(), fab / "repo")
    assert len(r.vencidas) == 1 and r.vencidas[0].startswith("`arquitetura/componentes/api`: docs/arquitetura.md mudou")
