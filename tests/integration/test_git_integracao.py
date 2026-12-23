"""Git da integração: clone bare, worktrees por persona, um commit por tarefa, conflitos e publicação."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.git_svc.integration import Autor, Integracao
from dark_factory.git_svc.worktrees import GitErro, Worktrees
from tests.support.git import commitar, git

AUTOR = Autor("Sofia (dark_factory)", "sofia@dark-factory.local")


@pytest.fixture
async def wt(tmp_path: Path, repo_remoto: Path) -> Worktrees:
    """Clone do remoto com o worktree de integração da SPEC-001 já preparado (sem fábrica nem personas)."""
    w = Worktrees(tmp_path / "fab")
    await w.clonar(str(repo_remoto))
    await w.preparar_integracao("SPEC-001", "main")
    return w


async def test_clone_e_bare_ignora_pastas_dos_provedores_e_cria_o_worktree_de_integracao(wt: Worktrees) -> None:
    assert (wt.repo / "HEAD").exists()
    assert ".cursor/" in (wt.repo / "info" / "exclude").read_text()
    assert (wt.pasta("SPEC-001", "integracao") / "app.py").exists()


async def test_tarefa_vira_um_commit_so_mesmo_com_varios_commits_do_executor(wt: Worktrees) -> None:
    diego = await wt.preparar_executor("SPEC-001", "diego")
    for i in range(4):
        commitar(diego, f"m{i}.py", f"x={i}\n", f"wip {i}")
    integ = Integracao(wt)
    r = await integ.integrar_tarefa("SPEC-001", "T-01", "Parser de personas", "diego", AUTOR)
    assert r.ok and r.conflitos == ()
    assert await integ.commits_da_spec("SPEC-001", "main") == ["T-01: Parser de personas"]
    autor = git(wt.pasta("SPEC-001", "integracao"), "log", "-1", "--format=%an|%B")
    assert autor.startswith("Sofia (dark_factory)|") and "Factory-Task: T-01" in autor


async def test_worktree_novo_de_executor_parte_do_que_ja_foi_integrado(wt: Worktrees) -> None:
    integ = Integracao(wt)
    diego = await wt.preparar_executor("SPEC-001", "diego")
    commitar(diego, "a.py", "a\n", "a")
    await integ.integrar_tarefa("SPEC-001", "T-01", "A", "diego", AUTOR)
    rafa = await wt.preparar_executor("SPEC-001", "rafa")
    assert (rafa / "a.py").exists()


async def test_conflito_bloqueia_novas_integracoes_ate_ser_resolvido_e_concluido(wt: Worktrees) -> None:
    integ = Integracao(wt)
    diego = await wt.preparar_executor("SPEC-001", "diego")
    rafa = await wt.preparar_executor("SPEC-001", "rafa")
    commitar(diego, "pyproject.toml", '[project]\nname = "alvo"\nversion = "0.2.0"\n', "bump diego")
    commitar(rafa, "pyproject.toml", '[project]\nname = "alvo"\nversion = "0.1.1"\n', "bump rafa")
    assert (await integ.integrar_tarefa("SPEC-001", "T-01", "Diego", "diego", AUTOR)).ok

    r = await integ.integrar_tarefa("SPEC-001", "T-02", "Rafa", "rafa", AUTOR)
    assert not r.ok and r.conflitos == ("pyproject.toml",)

    with pytest.raises(GitErro, match="conflito em aberto"):
        await integ.integrar_tarefa("SPEC-001", "T-03", "Outra", "diego", AUTOR)

    pendente = await integ.concluir_integracao("SPEC-001", "T-02", "Rafa", AUTOR)
    assert not pendente.ok

    integracao = wt.pasta("SPEC-001", "integracao")
    (integracao / "pyproject.toml").write_text('[project]\nname = "alvo"\nversion = "0.3.0"\n')
    git(integracao, "add", "pyproject.toml")
    final = await integ.concluir_integracao("SPEC-001", "T-02", "Rafa", AUTOR)
    assert final.ok
    assert await integ.commits_da_spec("SPEC-001", "main") == ["T-02: Rafa", "T-01: Diego"]


async def test_tarefa_sem_mudanca_e_recusada(wt: Worktrees) -> None:
    await wt.preparar_executor("SPEC-001", "diego")
    with pytest.raises(GitErro, match="nenhuma mudança"):
        await Integracao(wt).integrar_tarefa("SPEC-001", "T-01", "Vazia", "diego", AUTOR)


async def test_publicar_envia_a_branch_e_remover_spec_apaga_worktrees_e_branches(
    wt: Worktrees, repo_remoto: Path
) -> None:
    diego = await wt.preparar_executor("SPEC-001", "diego")
    commitar(diego, "a.py", "a\n", "a")
    await Integracao(wt).integrar_tarefa("SPEC-001", "T-01", "A", "diego", AUTOR)
    branch = await wt.publicar("SPEC-001")
    remotas = git(repo_remoto, "branch", "--list")
    assert branch in remotas

    await wt.remover_spec("SPEC-001")
    assert not (wt.raiz_fabrica / "worktrees" / "spec-001").exists()
    locais = git(wt.repo, "branch", "--list", "factory/*")
    assert locais.strip() == ""
