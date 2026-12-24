"""Lineage: os commits ficam gravados na linha do tempo enquanto o git ainda existe (tentativa, integração,
sincronização e merge), porque depois do merge worktrees e branches da spec são apagados."""

from __future__ import annotations

from typing import Any

import pytest

from dark_factory.domain.models import StatusSpec
from dark_factory.git_svc.integration import ler_log
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo
from tests.support.bancada import Bancada
from tests.support.git import commitar, git


@pytest.fixture
def b(bancada: Bancada) -> Bancada:
    bancada.fluxo.eventos.ouvir(LinhaDoTempo(bancada.store.runtime).gravar)
    return bancada


def _commits(b: Bancada, spec_id: str) -> list[dict[str, Any]]:
    return [ev for ev in LinhaDoTempo(b.store.runtime).da_spec(spec_id) if ev["tipo"] == "commit"]


async def test_tentativa_e_integracao_gravam_sha_autor_linhas_e_arquivos(b: Bancada) -> None:
    s = b.spec("Exportar")
    t = b.tarefa(s, "Serviço")
    pasta = await b.iniciar(s, t)
    commitar(pasta, "servico.py", "a = 1\nb = 2\n", "wip 1")
    commitar(pasta, "teste.py", "c = 3\n", "wip 2")
    await b.f.reportar_conclusao(b.diego, s, t, "feito")
    await b.f.integrar_tarefa(b.sofia, s, t)

    tentativa, integrado = _commits(b, s)
    assert tentativa["acao"] == "tentativa" and tentativa["tarefa"] == t
    (c,) = tentativa["commits"]
    assert c["tarefa"] == t and c["adicionadas"] == 3 and sorted(c["arquivos"]) == ["servico.py", "teste.py"]
    assert c["sha"] == git(pasta, "rev-parse", "HEAD").strip()

    assert integrado["acao"] == "integrado"
    (i,) = integrado["commits"]
    assert i["tarefa"] == t and i["mensagem"] == f"{t}: Serviço" and i["autor"].startswith("Sofia")
    assert i["adicionadas"] == 3 and i["removidas"] == 0
    assert i["sha"] == b.store.obter_tarefa(s, t).commit
    mensagem = git(b.worktrees.pasta(s, "integracao"), "log", "-1", "--format=%B")
    assert f"Factory-Spec: {s}" in mensagem


async def test_rebase_grava_o_retrato_com_os_shas_novos(b: Bancada) -> None:
    s = b.spec("Duas")
    t1, t2 = b.tarefa(s, "Um"), b.tarefa(s, "Dois")
    await b.executar(s, t1, "um.py", "um = 1\n")
    antigo = b.store.obter_tarefa(s, t1).commit
    b.commit_externo("externo.py")
    await b.executar(s, t2, "dois.py", "dois = 2\n")  # a última integração abre o PR, que sincroniza antes

    sinc = [ev for ev in _commits(b, s) if ev["acao"] == "sincronizado"]
    assert sinc, "o rebase deveria ter gravado um retrato"
    retrato = sinc[-1]["commits"]
    assert [c["tarefa"] for c in retrato] == [t1, t2]
    assert retrato[0]["sha"] != antigo


async def test_merge_grava_o_retrato_final_antes_de_apagar_os_worktrees(b: Bancada) -> None:
    s = b.spec("Uma")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert not b.worktrees.pasta(s, "integracao").exists()

    final = _commits(b, s)[-1]
    assert final["acao"] == "mergeado"
    head_main = git(b.remoto, "rev-parse", "main").strip()
    assert [c["sha"] for c in final["commits"]] == [head_main]
    assert final["merge_sha"] == head_main  # host local: fast-forward, sem merge commit


async def test_sem_mudanca_na_base_nao_grava_retrato_repetido(b: Bancada) -> None:
    s = b.spec("Quieta")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    assert [ev["acao"] for ev in _commits(b, s)] == ["tentativa", "integrado"]


def test_ler_log_entende_binario_e_commit_sem_trailer() -> None:
    saida = "\x1eabc\x1fDiego\x1fT-01: x\x1fT-01\n\n1\t2\ta.py\n-\t-\tlogo.png\n\x1edef\x1fAna\x1fwip\x1f\n"
    a, d = ler_log(saida)
    assert (a.sha, a.tarefa, a.adicionadas, a.removidas, a.arquivos) == ("abc", "T-01", 1, 2, ("a.py", "logo.png"))
    assert d.tarefa is None and d.arquivos == ()


async def test_reportar_sem_commit_novo_nao_grava_tentativa(b: Bancada) -> None:
    """Sem commit além da integração, o HEAD do executor seria um commit já integrado: nada a registrar."""
    s = b.spec("Sem commit")
    t = b.tarefa(s, "Nada")
    await b.iniciar(s, t)
    await b.f.reportar_conclusao(b.diego, s, t, "feito")
    assert _commits(b, s) == []


async def test_falha_ao_ler_os_commits_nao_impede_o_merge(b: Bancada, monkeypatch: pytest.MonkeyPatch) -> None:
    s = b.spec("Merge mesmo assim")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")

    async def quebra(spec_id: str) -> list[object]:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "saída estranha")

    monkeypatch.setattr(b.integracao, "registrados", quebra)
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")
    assert b.store.obter_spec(s).status is StatusSpec.ARQUIVADA
    assert all(ev["acao"] != "mergeado" for ev in _commits(b, s))


def test_ler_log_com_varios_factory_task_fica_com_o_primeiro() -> None:
    (c,) = ler_log("\x1eabc\x1fDiego\x1fx\x1fT-01,T-02\n")
    assert c.tarefa == "T-01"
