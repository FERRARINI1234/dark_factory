from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dark_factory.git_svc.integration import Autor, Integracao
from dark_factory.git_svc.worktrees import GitErro, Worktrees

AUTOR = Autor("Sofia (dark_factory)", "sofia@dark-factory.local")


def _commit(pasta: Path, arquivo: str, conteudo: str, msg: str) -> None:
    (pasta / arquivo).write_text(conteudo)
    subprocess.run(["git", "add", "-A"], cwd=pasta, check=True)
    subprocess.run(
        ["git", "-c", "user.name=d", "-c", "user.email=d@d", "commit", "-q", "-m", msg], cwd=pasta, check=True
    )


@pytest.fixture
async def wt(tmp_path: Path, repo_remoto: Path) -> Worktrees:
    w = Worktrees(tmp_path / "fab")
    await w.clonar(str(repo_remoto))
    await w.preparar_integracao("SPEC-001", "main")
    return w


async def test_clone_bare_e_exclude(wt: Worktrees) -> None:
    assert (wt.repo / "HEAD").exists()
    assert ".cursor/" in (wt.repo / "info" / "exclude").read_text()
    assert (wt.pasta("SPEC-001", "integracao") / "app.py").exists()


async def test_uma_tarefa_um_commit_mesmo_com_varios_commits_do_executor(wt: Worktrees) -> None:
    diego = await wt.preparar_executor("SPEC-001", "diego")
    for i in range(4):
        _commit(diego, f"m{i}.py", f"x={i}\n", f"wip {i}")
    integ = Integracao(wt)
    r = await integ.integrar_tarefa("SPEC-001", "T-01", "Parser de personas", "diego", AUTOR)
    assert r.ok and r.conflitos == ()
    assert await integ.commits_da_spec("SPEC-001", "main") == ["T-01: Parser de personas"]
    autor = subprocess.run(
        ["git", "log", "-1", "--format=%an|%B"], cwd=wt.pasta("SPEC-001", "integracao"), capture_output=True, text=True
    ).stdout
    assert autor.startswith("Sofia (dark_factory)|") and "Factory-Task: T-01" in autor


async def test_executor_recomeca_da_integracao_atual(wt: Worktrees) -> None:
    integ = Integracao(wt)
    diego = await wt.preparar_executor("SPEC-001", "diego")
    _commit(diego, "a.py", "a\n", "a")
    await integ.integrar_tarefa("SPEC-001", "T-01", "A", "diego", AUTOR)
    rafa = await wt.preparar_executor("SPEC-001", "rafa")
    assert (rafa / "a.py").exists()


async def test_conflito_devolve_arquivos_e_concluir_gera_commit(wt: Worktrees) -> None:
    integ = Integracao(wt)
    diego = await wt.preparar_executor("SPEC-001", "diego")
    rafa = await wt.preparar_executor("SPEC-001", "rafa")
    _commit(diego, "pyproject.toml", '[project]\nname = "alvo"\nversion = "0.2.0"\n', "bump diego")
    _commit(rafa, "pyproject.toml", '[project]\nname = "alvo"\nversion = "0.1.1"\n', "bump rafa")
    assert (await integ.integrar_tarefa("SPEC-001", "T-01", "Diego", "diego", AUTOR)).ok

    r = await integ.integrar_tarefa("SPEC-001", "T-02", "Rafa", "rafa", AUTOR)
    assert not r.ok and r.conflitos == ("pyproject.toml",)

    with pytest.raises(GitErro, match="conflito em aberto"):
        await integ.integrar_tarefa("SPEC-001", "T-03", "Outra", "diego", AUTOR)

    pendente = await integ.concluir_integracao("SPEC-001", "T-02", "Rafa", AUTOR)
    assert not pendente.ok

    integracao = wt.pasta("SPEC-001", "integracao")
    (integracao / "pyproject.toml").write_text('[project]\nname = "alvo"\nversion = "0.3.0"\n')
    subprocess.run(["git", "add", "pyproject.toml"], cwd=integracao, check=True)
    final = await integ.concluir_integracao("SPEC-001", "T-02", "Rafa", AUTOR)
    assert final.ok
    assert await integ.commits_da_spec("SPEC-001", "main") == ["T-02: Rafa", "T-01: Diego"]


async def test_tarefa_sem_mudanca_e_recusada(wt: Worktrees) -> None:
    await wt.preparar_executor("SPEC-001", "diego")
    with pytest.raises(GitErro, match="nenhuma mudança"):
        await Integracao(wt).integrar_tarefa("SPEC-001", "T-01", "Vazia", "diego", AUTOR)


async def test_publicar_e_limpar_spec(wt: Worktrees, repo_remoto: Path) -> None:
    diego = await wt.preparar_executor("SPEC-001", "diego")
    _commit(diego, "a.py", "a\n", "a")
    await Integracao(wt).integrar_tarefa("SPEC-001", "T-01", "A", "diego", AUTOR)
    branch = await wt.publicar("SPEC-001")
    remotas = subprocess.run(["git", "branch", "--list"], cwd=repo_remoto, capture_output=True, text=True).stdout
    assert branch in remotas

    await wt.remover_spec("SPEC-001")
    assert not (wt.raiz_fabrica / "worktrees" / "spec-001").exists()
    locais = subprocess.run(
        ["git", "branch", "--list", "factory/*"], cwd=wt.repo, capture_output=True, text=True
    ).stdout
    assert locais.strip() == ""
