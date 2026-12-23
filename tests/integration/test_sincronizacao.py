"""Specs sempre a partir da base atual: rebase quando a main anda e tarefa de sincronização quando há conflito."""

from __future__ import annotations

import pytest

from dark_factory.domain.models import StatusSpec, StatusTarefa
from dark_factory.mcp_server.tools import SINCRONIZACAO, Recusa
from tests.support.bancada import Bancada
from tests.support.git import git


async def _aprovar(b: Bancada, spec_id: str) -> None:
    assert b.store.obter_spec(spec_id).status is StatusSpec.EM_REVISAO
    await b.f.revisar_pr(b.otto, spec_id, "aprovar", "ok")


async def test_spec_nova_parte_da_main_atual_com_merges_e_commits_externos(bancada: Bancada) -> None:
    b = bancada
    s1 = b.spec("Primeira")
    await b.executar(s1, b.tarefa(s1, "A"), "a.py", "a = 1\n")
    await _aprovar(b, s1)
    assert b.store.obter_spec(s1).status is StatusSpec.ARQUIVADA

    b.commit_externo("externo.py", "x = 1\n")
    s2 = b.spec("Segunda")
    t = b.tarefa(s2, "B")
    pasta = await b.iniciar(s2, t)
    assert (pasta / "a.py").exists() and (pasta / "externo.py").exists()


async def test_main_andou_sem_conflito_rebase_mantem_um_commit_por_tarefa(bancada: Bancada) -> None:
    b = bancada
    s = b.spec("Duas tarefas")
    t1, t2 = b.tarefa(s, "Um"), b.tarefa(s, "Dois")
    await b.executar(s, t1, "um.py", "um = 1\n")
    b.commit_externo("externo.py", "x = 1\n")
    await b.executar(s, t2, "dois.py", "dois = 2\n")
    assert b.store.obter_spec(s).status is StatusSpec.EM_REVISAO
    await _aprovar(b, s)
    assert b.log_remoto()[:3] == ["T-02: Dois", "T-01: Um", "externo: externo.py"]
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA


async def test_conflito_com_a_main_vira_tarefa_de_sincronizacao_da_supervisora(bancada: Bancada) -> None:
    """O rebase para no conflito; Sofia resolve no worktree de integração e chama concluir_sincronizacao."""
    b = bancada
    s = b.spec("Conflito")
    t1 = b.tarefa(s, "Mudar app")
    outra = b.tarefa(s, "Outra")
    await b.executar(s, t1, "app.py", "print('da spec')\n")
    b.commit_externo("app.py", "print('de fora')\n")
    await b.executar(s, outra, "outra.py", "o = 1\n")

    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.EM_ANDAMENTO and spec.pr.url is None
    sinc = [t for t in b.store.listar_tarefas(s) if t.sistema == SINCRONIZACAO]
    assert len(sinc) == 1 and sinc[0].status is StatusTarefa.DOING and sinc[0].responsavel == b.sofia.uuid
    assert "app.py" in b.correio.mensagens[-1].texto
    assert await b.worktrees.rebase_em_andamento(s)

    with pytest.raises(Recusa, match="concluir_sincronizacao"):
        await b.f.integrar_tarefa(b.sofia, s, sinc[0].id)
    assert "Ainda há conflitos" in await b.f.concluir_sincronizacao(b.sofia, s)

    integracao = b.worktrees.pasta(s, "integracao")
    (integracao / "app.py").write_text("print('da spec e de fora')\n")
    git(integracao, "add", "app.py")
    assert "sincronizada" in await b.f.concluir_sincronizacao(b.sofia, s)

    assert b.store.obter_tarefa(s, sinc[0].id).status is StatusTarefa.DONE
    await _aprovar(b, s)
    assert b.arquivo_remoto("app.py") == "print('da spec e de fora')\n"
    assert b.log_remoto()[:3] == ["T-02: Outra", "T-01: Mudar app", "externo: app.py"]


async def test_main_andou_depois_do_pr_e_a_spec_sincroniza_antes_do_merge(bancada: Bancada) -> None:
    b = bancada
    s = b.spec("Merge tardio")
    await b.executar(s, b.tarefa(s, "A"), "a.py", "a = 1\n")
    b.commit_externo("tardio.py", "t = 1\n")
    await _aprovar(b, s)
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert b.log_remoto()[:2] == ["T-01: A", "externo: tardio.py"]
    assert b.arquivo_remoto("tardio.py") == "t = 1\n"
