"""Gates no fluxo da spec: o de integração devolve a tarefa; o de merge vira tarefa de correção antes do PR."""

from __future__ import annotations

from dataclasses import replace

from dark_factory.domain.models import Gate, StatusSpec, StatusTarefa
from dark_factory.mcp_server.tools import GATE_MERGE
from tests.support.bancada import Bancada
from tests.support.git import commitar

QUEBRADO = 'if [ -f quebrado.txt ]; then echo "FALHOU: quebrado.txt existe"; exit 1; fi; echo ok'


def _gate(b: Bancada, gate: Gate) -> None:
    b.store.salvar_fabrica(replace(b.store.carregar_fabrica(), gates=gate))
    b.store.commit("gate")


async def test_gate_de_integracao_que_falha_devolve_a_tarefa_e_a_correcao_integra(bancada: Bancada) -> None:
    """Nada da tarefa chega à integração enquanto o gate falha; Diego recebe a saída do gate."""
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
    await b.f.reportar_conclusao(b.diego, s, t, "corrigido")
    assert "integrada" in (await b.f.integrar_tarefa(b.sofia, s, t)).lower()

    assert await b.integracao.commits_da_spec(s, "main") == [f"{t}: Quebra"]
    logs = sorted((b.store.runtime / "gates" / s.lower()).glob(f"integracao-{t}-*.log"))
    assert len(logs) == 2


async def test_gate_de_merge_que_falha_vira_tarefa_e_a_correcao_libera_o_merge(bancada: Bancada) -> None:
    """O gate só falha com a combinação da spec e de um commit externo: só o merge pode pegar."""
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
    await b.f.reportar_conclusao(b.diego, s, corrigir.id, "a.py virou b.py")
    await b.f.integrar_tarefa(b.sofia, s, corrigir.id)

    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert b.log_remoto()[:2] == [f"{corrigir.id}: Corrigir falha do gate de merge", "T-01: A"]
