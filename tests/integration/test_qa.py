"""Etapa de QA antes do PR: só o comando vira um gate; com a persona, ela aprova ou reprova."""

from __future__ import annotations

from dataclasses import replace

import pytest

from dark_factory.domain.models import StatusSpec, StatusTarefa
from dark_factory.mcp_server.tools import QA_SMOKE, Recusa
from tests.support.bancada import Bancada
from tests.support.equipe import RAFA, SOFIA, persona
from tests.support.git import commitar

SMOKE = 'if [ -f quebrado.txt ]; then echo "SMOKE FALHOU"; exit 1; fi; echo smoke ok'


def _qa(b: Bancada, *, persona_qa: bool, comando: str | None = SMOKE) -> None:
    if persona_qa:
        b.store.salvar_persona(persona("Rafa", RAFA, SOFIA, funcao="QA"))
    b.store.salvar_fabrica(replace(b.store.carregar_fabrica(), qa=RAFA if persona_qa else None, comando_qa=comando))
    b.store.commit("qa")


async def test_reprovacao_vira_tarefas_e_a_aprovacao_abre_o_pr(bancada: Bancada) -> None:
    b = bancada
    _qa(b, persona_qa=True)
    rafa = b.store.obter_persona(RAFA)
    s = b.spec("Login")
    await b.executar(s, b.tarefa(s, "Tela"), "login.py", "x = 1\n")

    assert b.store.obter_spec(s).status is StatusSpec.EM_QA and not b.store.obter_spec(s).pr.url
    aviso = b.correio.mensagens[-1]
    assert aviso.para == RAFA and "qa_aprovar" in aviso.texto and "smoke ok" in aviso.texto
    with pytest.raises(Recusa, match="Só a persona de QA"):
        await b.f.qa_aprovar(b.sofia, s)
    with pytest.raises(Recusa, match="ao menos um motivo"):
        await b.f.qa_reprovar(rafa, s, ["  "])

    resposta = await b.f.qa_reprovar(rafa, s, ["senha aparece no log", "botão sem rótulo"])

    correcoes = [t for t in b.store.listar_tarefas(s) if t.criada_por == RAFA]
    assert [t.titulo for t in correcoes] == ["QA: senha aparece no log", "QA: botão sem rótulo"]
    assert all(t.status is StatusTarefa.TODO and t.responsavel is None for t in correcoes)
    assert all(t.id in resposta for t in correcoes)
    assert b.store.obter_spec(s).status is StatusSpec.EM_ANDAMENTO
    assert b.correio.mensagens[-1].para == SOFIA and "QA reprovou" in b.correio.mensagens[-1].texto

    for i, t in enumerate(correcoes):
        b.f.delegar_tarefa(b.sofia, "Diego", "corrija", s, t.id)
        await b.executar(s, t.id, f"fix{i}.py", "ok = 1\n")
    assert b.store.obter_spec(s).status is StatusSpec.EM_QA

    await b.f.qa_aprovar(rafa, s, "tudo certo")
    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.EM_REVISAO and spec.pr.url
    with pytest.raises(Recusa, match="não está em QA"):
        await b.f.qa_aprovar(rafa, s)


async def test_so_o_comando_de_qa_e_um_gate_antes_do_pr(bancada: Bancada) -> None:
    b = bancada
    _qa(b, persona_qa=False)
    s = b.spec("Smoke")
    await b.executar(s, b.tarefa(s, "Quebra"), "quebrado.txt", "x\n")

    spec = b.store.obter_spec(s)
    assert spec.status is StatusSpec.EM_ANDAMENTO and not spec.pr.url
    corrigir = next(t for t in b.store.listar_tarefas(s) if t.sistema == QA_SMOKE)
    assert "SMOKE FALHOU" in b.correio.mensagens[-1].texto

    b.f.delegar_tarefa(b.sofia, "Diego", "corrija", s, corrigir.id)
    pasta = await b.iniciar(s, corrigir.id)
    (pasta / "quebrado.txt").unlink()
    commitar(pasta, "certo.py", "ok = 1\n", "fix")
    await b.f.reportar_conclusao(b.diego, s, corrigir.id, "corrigido")
    await b.f.integrar_tarefa(b.sofia, s, corrigir.id)
    assert b.store.obter_spec(s).status is StatusSpec.EM_REVISAO


async def test_persona_de_qa_nao_pode_ser_dispensada(bancada: Bancada) -> None:
    b = bancada
    _qa(b, persona_qa=True, comando=None)
    with pytest.raises(Recusa, match="QA da fábrica"):
        await b.f.dispensar_persona(b.sofia, "Rafa", "sem uso")
