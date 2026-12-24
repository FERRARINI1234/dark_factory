from __future__ import annotations

from collections.abc import Iterable

from dark_factory.domain.models import StatusSpec, StatusTarefa, Tarefa


class TransicaoInvalida(Exception):
    pass


_TAREFA: dict[StatusTarefa, frozenset[StatusTarefa]] = {
    StatusTarefa.TODO: frozenset({StatusTarefa.DOING}),
    StatusTarefa.DOING: frozenset({StatusTarefa.BLOCK, StatusTarefa.DONE}),
    StatusTarefa.BLOCK: frozenset({StatusTarefa.DOING}),
    StatusTarefa.DONE: frozenset(),
}

_SPEC: dict[StatusSpec, frozenset[StatusSpec]] = {
    StatusSpec.RASCUNHO: frozenset({StatusSpec.EM_ANDAMENTO}),
    StatusSpec.EM_ANDAMENTO: frozenset({StatusSpec.TRAVADA, StatusSpec.CONCLUIDA}),
    StatusSpec.TRAVADA: frozenset({StatusSpec.EM_ANDAMENTO}),
    StatusSpec.CONCLUIDA: frozenset({StatusSpec.EM_QA, StatusSpec.PR_ABERTO, StatusSpec.EM_ANDAMENTO}),
    StatusSpec.EM_QA: frozenset({StatusSpec.PR_ABERTO, StatusSpec.EM_ANDAMENTO}),
    StatusSpec.PR_ABERTO: frozenset({StatusSpec.EM_REVISAO}),
    StatusSpec.EM_REVISAO: frozenset({StatusSpec.APROVADA, StatusSpec.MUDANCAS_PEDIDAS}),
    StatusSpec.MUDANCAS_PEDIDAS: frozenset({StatusSpec.EM_ANDAMENTO}),
    StatusSpec.APROVADA: frozenset(
        {StatusSpec.MERGEADA, StatusSpec.AGUARDANDO_POLITICA, StatusSpec.EM_ANDAMENTO, StatusSpec.AGUARDANDO_DONO}
    ),
    StatusSpec.AGUARDANDO_DONO: frozenset(
        {
            StatusSpec.MERGEADA,
            StatusSpec.AGUARDANDO_POLITICA,
            StatusSpec.EM_ANDAMENTO,
            StatusSpec.MUDANCAS_PEDIDAS,
            StatusSpec.ARQUIVADA,
        }
    ),
    StatusSpec.AGUARDANDO_POLITICA: frozenset({StatusSpec.MERGEADA, StatusSpec.ARQUIVADA}),
    StatusSpec.MERGEADA: frozenset({StatusSpec.ARQUIVADA}),
    StatusSpec.ARQUIVADA: frozenset(),
}


def validar_transicao_tarefa(tarefa: Tarefa, nova: StatusTarefa) -> None:
    if nova not in _TAREFA[tarefa.status]:
        raise TransicaoInvalida(f"{tarefa.id}: {tarefa.status} → {nova} não é permitido")
    if nova is StatusTarefa.DONE and not tarefa.commit:
        raise TransicaoInvalida(f"{tarefa.id}: só vai para done com o commit integrado")
    if nova is StatusTarefa.BLOCK and not tarefa.bloqueio:
        raise TransicaoInvalida(f"{tarefa.id}: bloquear exige um motivo")


def validar_transicao_spec(atual: StatusSpec, nova: StatusSpec) -> None:
    if nova not in _SPEC[atual]:
        raise TransicaoInvalida(f"spec: {atual} → {nova} não é permitido")


def status_derivado_da_spec(atual: StatusSpec, tarefas: Iterable[Tarefa]) -> StatusSpec:
    """Status que a spec deve assumir dado o estado das tarefas, enquanto ela está em execução."""
    if atual not in (StatusSpec.EM_ANDAMENTO, StatusSpec.TRAVADA):
        return atual
    lista = list(tarefas)
    if not lista:
        return StatusSpec.EM_ANDAMENTO
    if any(t.status is StatusTarefa.BLOCK for t in lista):
        return StatusSpec.TRAVADA
    if all(t.status is StatusTarefa.DONE for t in lista):
        return StatusSpec.CONCLUIDA
    return StatusSpec.EM_ANDAMENTO
