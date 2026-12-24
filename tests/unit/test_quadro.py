"""Quadro de tarefas: `montar_quadro` é pura, então cada regra se testa com specs, tarefas e eventos à mão."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dark_factory.admin.quadro import EntradaQuadro, Limites, duracao, montar_quadro, texto_do_quadro
from dark_factory.domain.models import Fabrica, Spec, StatusSpec, StatusTarefa, Tarefa
from dark_factory.orchestrator.events import Evento
from dark_factory.quality.gates import GatesEmCurso
from tests.support.equipe import DIEGO, OTTO, persona

AGORA = datetime.fromisoformat("2026-12-24T15:00:00-03:00")
LIMITES = Limites(andamento_s=2 * 3600, bloqueada_s=4 * 3600)


def spec(sid: str, status: StatusSpec = StatusSpec.EM_ANDAMENTO) -> Spec:
    return Spec(sid, f"Título {sid}", status, None, None, AGORA - timedelta(days=1), sid.lower())


def tarefa(sid: str, tid: str, status: StatusTarefa, responsavel: str | None = DIEGO, **campos: Any) -> Tarefa:
    return replace(Tarefa(tid, sid, f"Tarefa {tid}", status, responsavel=responsavel), **campos)


def ev(sid: str, tid: str, status: str, ha_min: float, acao: str | None = None) -> dict[str, Any]:
    em = (AGORA - timedelta(minutes=ha_min)).isoformat()
    return {"tipo": "tarefa", "em": em, "spec": sid, "tarefa": tid, "status": status, "acao": acao}


def entrada(
    specs: list[Spec],
    tarefas: list[Tarefa],
    eventos: list[dict[str, Any]] | None = None,
    **campos: Any,
) -> EntradaQuadro:
    base = EntradaQuadro(
        specs=specs,
        tarefas={s.id: [t for t in tarefas if t.spec == s.id] for s in specs},
        eventos={s.id: sorted((e for e in eventos or [] if e["spec"] == s.id), key=lambda e: e["em"]) for s in specs},
        personas={DIEGO: persona("Diego", DIEGO), OTTO: persona("Otto", OTTO)},
        gates_em_curso={},
        travadas=frozenset(),
        limites=LIMITES,
    )
    return replace(base, **campos)


def unico(q: Any, status: StatusTarefa) -> Any:
    (c,) = q.cartoes(status)
    return c


# ---------- colunas (K1) ----------


def test_cada_tarefa_das_specs_abertas_cai_na_coluna_do_seu_status() -> None:
    s1, s2 = spec("SPEC-001"), spec("SPEC-002", StatusSpec.PR_ABERTO)
    q = montar_quadro(
        entrada(
            [s1, s2],
            [
                tarefa("SPEC-001", "T-01", StatusTarefa.TODO),
                tarefa("SPEC-001", "T-02", StatusTarefa.DOING),
                tarefa("SPEC-002", "T-01", StatusTarefa.BLOCK, bloqueio="falta acesso"),
                tarefa("SPEC-002", "T-02", StatusTarefa.DONE),
            ],
        ),
        AGORA,
    )
    assert [st for st, _ in q.colunas] == [StatusTarefa.TODO, StatusTarefa.DOING, StatusTarefa.BLOCK, StatusTarefa.DONE]
    assert [(c.spec, c.tarefa) for c in q.cartoes(StatusTarefa.DOING)] == [("SPEC-001", "T-02")]
    assert unico(q, StatusTarefa.BLOCK).bloqueio == "falta acesso"
    assert [s.id for s in q.specs] == ["SPEC-001", "SPEC-002"]


@pytest.mark.parametrize("fechada", [StatusSpec.MERGEADA, StatusSpec.ARQUIVADA])
def test_specs_mergeadas_e_arquivadas_ficam_fora(fechada: StatusSpec) -> None:
    q = montar_quadro(entrada([spec("SPEC-001", fechada)], [tarefa("SPEC-001", "T-01", StatusTarefa.DONE)]), AGORA)
    assert q.specs == () and all(c == () for _, c in q.colunas)


def test_cartao_traz_responsavel_sistema_e_revisao_pendente() -> None:
    t = tarefa("SPEC-001", "S-01", StatusTarefa.DOING, OTTO, sistema="sincronizacao", aguardando_revisao=True)
    c = unico(montar_quadro(entrada([spec("SPEC-001")], [t]), AGORA), StatusTarefa.DOING)
    assert c.responsavel is not None and c.responsavel.nome == "Otto"
    assert c.sistema == "sincronizacao" and c.aguardando_revisao
    d = c.como_dict()
    assert d["responsavel"]["provedor"] == "claude" and d["status"] == "doing"


def test_tarefa_sem_responsavel_nao_quebra() -> None:
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.TODO, None)]), AGORA)
    assert unico(q, StatusTarefa.TODO).como_dict()["responsavel"] is None


# ---------- tempo na coluna (K2) ----------


def test_desde_e_quando_entrou_no_status_atual_nao_a_criacao() -> None:
    eventos = [ev("SPEC-001", "T-01", "todo", 120, "criada"), ev("SPEC-001", "T-01", "doing", 10, "iniciada")]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    assert unico(q, StatusTarefa.DOING).desde == AGORA - timedelta(minutes=10)


def test_eventos_repetidos_no_mesmo_status_nao_reiniciam_o_tempo() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 50, "iniciada"), ev("SPEC-001", "T-01", "doing", 5)]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    assert unico(q, StatusTarefa.DOING).desde == AGORA - timedelta(minutes=50)


def test_tarefa_que_saiu_e_voltou_para_doing_conta_da_volta() -> None:
    eventos = [
        ev("SPEC-001", "T-01", "doing", 300, "iniciada"),
        ev("SPEC-001", "T-01", "block", 200, "bloqueada"),
        ev("SPEC-001", "T-01", "doing", 30, "iniciada"),
    ]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    c = unico(q, StatusTarefa.DOING)
    assert c.desde == AGORA - timedelta(minutes=30) and not c.parada


def test_eventos_de_outra_tarefa_e_de_outros_tipos_sao_ignorados() -> None:
    eventos = [
        ev("SPEC-001", "T-02", "doing", 500),
        {"tipo": "gate", "em": AGORA.isoformat(), "spec": "SPEC-001", "tarefa": "T-01", "ok": True},
    ]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    assert unico(q, StatusTarefa.DOING).desde is None


# ---------- parada (K3) ----------


def test_doing_alem_do_limite_fica_parada_com_o_motivo() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 190)]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    c = unico(q, StatusTarefa.DOING)
    assert c.parada and c.motivo_parada == "sem atividade há 3 h 10 min"


def test_doing_abaixo_do_limite_nao_fica_parada() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 110)]
    q = montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA)
    assert not unico(q, StatusTarefa.DOING).parada


def test_bloqueada_usa_o_limite_de_ociosidade_e_pode_ser_desligada() -> None:
    eventos = [ev("SPEC-001", "T-01", "block", 5 * 60)]
    tarefas = [tarefa("SPEC-001", "T-01", StatusTarefa.BLOCK)]
    assert unico(montar_quadro(entrada([spec("SPEC-001")], tarefas, eventos), AGORA), StatusTarefa.BLOCK).parada
    sem_limite = entrada([spec("SPEC-001")], tarefas, eventos, limites=Limites(7200, None))
    assert not unico(montar_quadro(sem_limite, AGORA), StatusTarefa.BLOCK).parada


def test_todo_e_done_nunca_ficam_paradas() -> None:
    eventos = [ev("SPEC-001", "T-01", "todo", 9000), ev("SPEC-001", "T-02", "done", 9000)]
    tarefas = [tarefa("SPEC-001", "T-01", StatusTarefa.TODO), tarefa("SPEC-001", "T-02", StatusTarefa.DONE)]
    q = montar_quadro(entrada([spec("SPEC-001")], tarefas, eventos, travadas=frozenset({DIEGO})), AGORA)
    assert not unico(q, StatusTarefa.TODO).parada and not unico(q, StatusTarefa.DONE).parada
    assert not unico(q, StatusTarefa.DONE).persona_travada


def test_responsavel_travado_deixa_a_tarefa_parada_mesmo_sem_eventos() -> None:
    q = montar_quadro(
        entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], travadas=frozenset({DIEGO})),
        AGORA,
    )
    c = unico(q, StatusTarefa.DOING)
    assert c.persona_travada and c.motivo_parada == "persona travada"


def test_parados_vem_primeiro_na_coluna_depois_os_mais_antigos() -> None:
    eventos = [
        ev("SPEC-001", "T-01", "doing", 20),
        ev("SPEC-001", "T-02", "doing", 60),
        ev("SPEC-001", "T-03", "doing", 400),
    ]
    tarefas = [tarefa("SPEC-001", f"T-0{i}", StatusTarefa.DOING) for i in (1, 2, 3, 4)]
    q = montar_quadro(entrada([spec("SPEC-001")], tarefas, eventos), AGORA)
    assert [c.tarefa for c in q.cartoes(StatusTarefa.DOING)] == ["T-03", "T-02", "T-01", "T-04"]


def test_limites_derivam_do_turno_e_da_ociosidade_da_fabrica() -> None:
    f = Fabrica(raiz=Path("/tmp/df"), nome="f", repo_alvo="x")
    assert Limites.da_fabrica(f) == Limites(4 * 1800, 4 * 3600)
    assert Limites.da_fabrica(replace(f, ociosidade_max_h=None)).bloqueada_s is None


# ---------- gate rodando ----------


def test_gate_em_curso_aparece_no_cartao_da_tarefa() -> None:
    q = montar_quadro(
        entrada(
            [spec("SPEC-001")],
            [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)],
            gates_em_curso={("SPEC-001", "T-01"): "integracao-T-01"},
        ),
        AGORA,
    )
    assert unico(q, StatusTarefa.DOING).gate_rodando == "integracao-T-01"


def test_gates_em_curso_entra_no_inicio_e_sai_no_fim() -> None:
    g = GatesEmCurso()
    g.ouvir(Evento("gate_inicio", {"spec": "spec-001", "tarefa": "T-01", "rotulo": "integracao-T-01"}))
    g.ouvir(Evento("gate_inicio", {"spec": "SPEC-001", "tarefa": None, "rotulo": "merge"}))
    assert g.agora() == {("SPEC-001", "T-01"): "integracao-T-01"}
    g.ouvir(Evento("gate", {"spec": "SPEC-001", "tarefa": "T-01", "rotulo": "integracao-T-01", "ok": True}))
    g.ouvir(Evento("gate", {"spec": "SPEC-009", "tarefa": "T-09", "ok": False}))
    assert g.agora() == {}


# ---------- texto ----------


def test_texto_lista_as_colunas_e_marca_o_que_esta_parado() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 190)]
    tarefas = [tarefa("SPEC-001", "T-01", StatusTarefa.DOING), tarefa("SPEC-001", "T-02", StatusTarefa.TODO)]
    q = montar_quadro(entrada([spec("SPEC-001")], tarefas, eventos), AGORA)
    texto = texto_do_quadro(q.como_dict())
    assert "Em andamento (1)" in texto and "A fazer (1)" in texto
    assert "SPEC-001/T-01 Tarefa T-01 · Diego (claude) · há 3 h 10 min · PARADA: sem atividade há 3 h 10 min" in texto
    assert "A fazer" not in texto_do_quadro(q.como_dict(), so_andamento=True)


def test_texto_do_quadro_vazio() -> None:
    assert "nenhuma spec aberta" in texto_do_quadro(montar_quadro(entrada([], []), AGORA).como_dict())


@pytest.mark.parametrize(
    ("s", "texto"), [(59, "0 min"), (600, "10 min"), (3600, "1 h"), (5400, "1 h 30 min"), (90000, "1 d 1 h")]
)
def test_duracao_legivel(s: float, texto: str) -> None:
    assert duracao(s) == texto


def test_devolucao_recente_reinicia_a_contagem_de_parada_mas_nao_o_tempo_na_coluna() -> None:
    """Em andamento há 5 h, mas devolvida há 10 min: está na coluna há 5 h e não está parada."""
    eventos = [ev("SPEC-001", "T-01", "doing", 300), ev("SPEC-001", "T-01", "doing", 10, acao="devolvida")]
    c = unico(
        montar_quadro(entrada([spec("SPEC-001")], [tarefa("SPEC-001", "T-01", StatusTarefa.DOING)], eventos), AGORA),
        StatusTarefa.DOING,
    )
    assert c.desde == AGORA - timedelta(minutes=300) and not c.parada


def test_persona_travada_so_marca_a_tarefa_em_andamento() -> None:
    tarefas = [tarefa("SPEC-001", "T-01", StatusTarefa.DOING), tarefa("SPEC-001", "T-02", StatusTarefa.BLOCK)]
    eventos = [ev("SPEC-001", "T-02", "block", 10)]
    q = montar_quadro(entrada([spec("SPEC-001")], tarefas, eventos, travadas=frozenset({DIEGO})), AGORA)
    assert unico(q, StatusTarefa.DOING).motivo_parada == "persona travada"
    bloqueada = unico(q, StatusTarefa.BLOCK)
    assert not bloqueada.persona_travada and not bloqueada.parada


# ---------- parada pela atividade da persona ----------


def test_turno_recente_da_persona_dona_tira_a_parada() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 190)]
    t = tarefa("SPEC-001", "T-01", StatusTarefa.DOING)
    atividade = {DIEGO: AGORA - timedelta(minutes=20)}
    q = montar_quadro(entrada([spec("SPEC-001")], [t], eventos, atividade=atividade), AGORA)
    assert not unico(q, StatusTarefa.DOING).parada


def test_turno_antigo_da_persona_nao_tira_a_parada_e_o_motivo_conta_dele() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 300)]
    t = tarefa("SPEC-001", "T-01", StatusTarefa.DOING)
    atividade = {DIEGO: AGORA - timedelta(minutes=190), OTTO: AGORA}
    q = montar_quadro(entrada([spec("SPEC-001")], [t], eventos, atividade=atividade), AGORA)
    assert unico(q, StatusTarefa.DOING).motivo_parada == "sem atividade há 3 h 10 min"


def test_gate_rodando_nunca_e_parada() -> None:
    eventos = [ev("SPEC-001", "T-01", "doing", 300)]
    t = tarefa("SPEC-001", "T-01", StatusTarefa.DOING)
    q = montar_quadro(entrada([spec("SPEC-001")], [t], eventos, gates_em_curso={("SPEC-001", "T-01"): "pytest"}), AGORA)
    assert not unico(q, StatusTarefa.DOING).parada
