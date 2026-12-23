from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import Gate, StatusSpec, StatusTarefa
from dark_factory.mcp_server.tools import GATE_MERGE
from tests.support.bancada import Bancada
from tests.support.git import commitar

QUEBRADO = 'if [ -f quebrado.txt ]; then echo "FALHOU: quebrado.txt existe"; exit 1; fi; echo ok'


def _gate(b: Bancada, gate: Gate) -> None:
    b.store.salvar_fabrica(replace(b.store.carregar_fabrica(), gates=gate))
    b.store.commit("gate")


async def test_at04_at05_gate_de_integracao_devolve_e_depois_integra(bancada: Bancada) -> None:
    b = bancada
    _gate(b, Gate(QUEBRADO, merge=False))
    s = b.spec("Gate")
    t = b.tarefa(s, "Quebra")
    resposta = await b.executar(s, t, "quebrado.txt", "x\n")

    assert "devolvida a Diego" in resposta
    tarefa = b.store.obter_tarefa(s, t)
    assert tarefa.status is StatusTarefa.DOING and not tarefa.aguardando_revisao
    aviso = b.correio.mensagens[-1]
    assert aviso.para == b.diego.uuid and "FALHOU: quebrado.txt existe" in aviso.texto
    assert await b.integracao.commits_da_spec(s, "main") == []
    integracao = b.worktrees.pasta(s, "integracao")
    assert not (integracao / "quebrado.txt").exists()

    executor = b.worktree_do_diego(s)
    (executor / "quebrado.txt").unlink()
    commitar(executor, "certo.py", "ok = True\n", "fix")
    b.f.reportar_conclusao(b.diego, s, t, "corrigido")
    assert "integrada" in (await b.f.integrar_tarefa(b.sofia, s, t)).lower()

    assert await b.integracao.commits_da_spec(s, "main") == [f"{t}: Quebra"]
    logs = sorted((b.store.runtime / "gates" / s.lower()).glob(f"integracao-{t}-*.log"))
    assert len(logs) == 2


async def test_at06_gate_de_merge_falha_vira_tarefa_e_correcao_libera_o_pr(bancada: Bancada) -> None:
    b = bancada
    _gate(
        b,
        Gate("if [ -f a.py ] && [ -f externo.py ]; then echo 'a.py e externo.py juntos'; exit 1; fi", integracao=False),
    )
    s = b.spec("Merge")
    await b.executar(s, b.tarefa(s, "A"), "a.py", "a = 1\n")
    assert b.store.obter_spec(s).status is StatusSpec.EM_REVISAO

    b.commit_externo("externo.py", "x = 1\n")
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")

    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.EM_ANDAMENTO and spec.pr.status != "mergeado"
    corrigir = next(t for t in b.store.listar_tarefas(s) if t.sistema == GATE_MERGE)
    assert corrigir.status is StatusTarefa.TODO
    assert "a.py e externo.py juntos" in b.correio.mensagens[-1].texto
    assert b.log_remoto()[0] == "externo: externo.py"  # nada da spec chegou à main

    b.f.delegar_tarefa(b.sofia, "Diego", "corrija", s, corrigir.id)
    pasta = await b.iniciar(s, corrigir.id)
    (pasta / "a.py").unlink()
    commitar(pasta, "b.py", "b = 1\n", "fix")
    b.f.reportar_conclusao(b.diego, s, corrigir.id, "a.py virou b.py")
    await b.f.integrar_tarefa(b.sofia, s, corrigir.id)

    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert b.log_remoto()[:2] == [f"{corrigir.id}: Corrigir falha do gate de merge", "T-01: A"]


async def test_gate_vem_do_factory_md_commitado(bancada: Bancada) -> None:
    b = bancada
    _gate(b, Gate("true"))
    fabrica_md = b.store.raiz / "FACTORY.md"
    fabrica_md.write_text(fabrica_md.read_text().replace("comando: 'true'", "comando: 'false'"))
    assert "comando: 'false'" in fabrica_md.read_text()
    b.store.commit("outra coisa")
    assert b.store.carregar_fabrica_commitada().gates == Gate("true")
    assert b.store.fabrica_alterada_fora()


def test_at11_doctor_avisa_sem_gate_e_factory_md_alterado(
    tmp_path: Path, repo_remoto: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)  # não roda os CLIs da máquina
    runner = CliRunner()
    pasta = tmp_path / "fab"
    assert (
        runner.invoke(app, ["factory", "new", str(pasta), "--nome", "Alfa", "--repo", str(repo_remoto)]).exit_code == 0
    )
    saida = runner.invoke(app, ["doctor"]).output
    assert "Alfa: sem gate" in saida and "não commitada" not in saida

    with (pasta / "FACTORY.md").open("a") as f:
        f.write("\nmudança à mão\n")
    assert "Alfa: FACTORY.md tem mudança não commitada" in runner.invoke(app, ["doctor"]).output

    pasta2 = tmp_path / "fab2"
    r = runner.invoke(
        app, ["factory", "new", str(pasta2), "--nome", "Beta", "--repo", str(repo_remoto), "--gate", "uv run pytest -q"]
    )
    assert r.exit_code == 0
    assert "Beta: sem gate" not in runner.invoke(app, ["doctor"]).output
