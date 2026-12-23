"""Regras de transição de tarefas e specs, e o status da spec derivado das tarefas."""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dark_factory.domain.models import StatusSpec, StatusTarefa, Tarefa
from dark_factory.domain.states import (
    TransicaoInvalida,
    status_derivado_da_spec,
    validar_transicao_spec,
    validar_transicao_tarefa,
)


def _tarefa(status: StatusTarefa, **kw: object) -> Tarefa:
    return replace(Tarefa(id="T-01", spec="SPEC-001", titulo="x", status=status), **kw)  # type: ignore[arg-type]


def test_tarefa_so_vai_para_done_com_commit() -> None:
    with pytest.raises(TransicaoInvalida, match="commit"):
        validar_transicao_tarefa(_tarefa(StatusTarefa.DOING), StatusTarefa.DONE)
    validar_transicao_tarefa(_tarefa(StatusTarefa.DOING, commit="abc"), StatusTarefa.DONE)


def test_tarefa_so_bloqueia_com_motivo() -> None:
    with pytest.raises(TransicaoInvalida, match="motivo"):
        validar_transicao_tarefa(_tarefa(StatusTarefa.DOING), StatusTarefa.BLOCK)
    validar_transicao_tarefa(_tarefa(StatusTarefa.DOING, bloqueio="sem acesso"), StatusTarefa.BLOCK)


def test_tarefa_em_todo_nao_pula_direto_para_done() -> None:
    with pytest.raises(TransicaoInvalida):
        validar_transicao_tarefa(_tarefa(StatusTarefa.TODO, commit="abc"), StatusTarefa.DONE)


@given(st.sampled_from(list(StatusTarefa)))
def test_tarefa_em_done_nao_sai_de_done(nova: StatusTarefa) -> None:
    with pytest.raises(TransicaoInvalida):
        validar_transicao_tarefa(_tarefa(StatusTarefa.DONE, commit="abc", bloqueio="x"), nova)


def test_spec_so_abre_pr_depois_de_concluida() -> None:
    with pytest.raises(TransicaoInvalida):
        validar_transicao_spec(StatusSpec.EM_ANDAMENTO, StatusSpec.PR_ABERTO)
    validar_transicao_spec(StatusSpec.CONCLUIDA, StatusSpec.PR_ABERTO)


def test_spec_so_e_mergeada_depois_de_aprovada() -> None:
    with pytest.raises(TransicaoInvalida):
        validar_transicao_spec(StatusSpec.EM_REVISAO, StatusSpec.MERGEADA)
    validar_transicao_spec(StatusSpec.APROVADA, StatusSpec.MERGEADA)


def test_spec_conclui_quando_todas_as_tarefas_estao_em_done() -> None:
    feitas = [_tarefa(StatusTarefa.DONE, commit="a"), _tarefa(StatusTarefa.DONE, commit="b")]
    assert status_derivado_da_spec(StatusSpec.EM_ANDAMENTO, feitas) is StatusSpec.CONCLUIDA
    parcial = [*feitas, _tarefa(StatusTarefa.DOING)]
    assert status_derivado_da_spec(StatusSpec.EM_ANDAMENTO, parcial) is StatusSpec.EM_ANDAMENTO


def test_tarefa_bloqueada_trava_a_spec_e_desbloquear_destrava() -> None:
    tarefas = [_tarefa(StatusTarefa.DONE, commit="a"), _tarefa(StatusTarefa.BLOCK, bloqueio="x")]
    assert status_derivado_da_spec(StatusSpec.EM_ANDAMENTO, tarefas) is StatusSpec.TRAVADA
    destravada = [_tarefa(StatusTarefa.DONE, commit="a"), _tarefa(StatusTarefa.DOING)]
    assert status_derivado_da_spec(StatusSpec.TRAVADA, destravada) is StatusSpec.EM_ANDAMENTO


def test_spec_sem_tarefas_nao_conclui() -> None:
    assert status_derivado_da_spec(StatusSpec.EM_ANDAMENTO, []) is StatusSpec.EM_ANDAMENTO


def test_spec_fora_de_execucao_nao_muda_pelas_tarefas() -> None:
    feitas = [_tarefa(StatusTarefa.DONE, commit="a")]
    assert status_derivado_da_spec(StatusSpec.PR_ABERTO, feitas) is StatusSpec.PR_ABERTO
