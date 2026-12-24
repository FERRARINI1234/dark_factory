"""Relatório de entregas: agregação pura por período sobre specs, linha do tempo e traces."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dark_factory.admin.lineage import EntradaLineage
from dark_factory.admin.relatorio import (
    COLUNAS_CSV,
    Periodo,
    csv_do_relatorio,
    markdown_do_relatorio,
    montar_relatorio,
    periodo_de,
    tempo_por_etapa,
)
from dark_factory.domain.models import PullRequest, Spec, StatusSpec, StatusTarefa, Tarefa
from tests.support.equipe import DIEGO

AGORA = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)  # quinta-feira


def dia(dias_atras: float, horas: float = 0) -> datetime:
    return AGORA - timedelta(days=dias_atras) + timedelta(hours=horas)


def ev(quando: datetime, sid: str, tipo: str = "spec", **campos: Any) -> dict[str, Any]:
    return {"tipo": tipo, "em": quando.isoformat(), "spec": sid, **campos}


def entrada(
    sid: str,
    criada: datetime,
    eventos: list[dict[str, Any]],
    pr_status: str | None = "mergeado",
    custo: float = 0.0,
) -> EntradaLineage:
    pr = PullRequest(f"https://github.com/o/r/pull/{sid[-1]}", pr_status) if pr_status else PullRequest()
    spec = Spec(sid, f"Spec {sid}", StatusSpec.ARQUIVADA, None, None, criada, sid.lower(), pr=pr)
    tarefas = [Tarefa("T-01", sid, "Uma", StatusTarefa.DONE, responsavel=DIEGO)]
    spans = [{"em": criada.isoformat(), "spec": sid, "tarefa": "T-01", "custo_usd": custo}] if custo else []
    return EntradaLineage(spec, tarefas, sorted(eventos, key=lambda e: e["em"]), spans, {})


def entregue(sid: str, merge: datetime, horas: float = 6, revisoes: tuple[str, ...] = ("aprovar",)) -> EntradaLineage:
    """Spec que nasce `horas` antes do merge: 50% em tarefas, PR aberto, revisões e merge."""
    criada = merge - timedelta(hours=horas)
    pr_em = criada + timedelta(hours=horas / 2)
    eventos = [ev(pr_em, sid, status="pr_aberto"), ev(pr_em + timedelta(minutes=1), sid, status="em_revisao")]
    for i, decisao in enumerate(revisoes):
        eventos.append(ev(pr_em + timedelta(minutes=10 + i), sid, "revisao", decisao=decisao, revisor="x"))
    eventos += [ev(merge, sid, status="mergeada"), ev(merge, sid, status="arquivada")]
    return entrada(sid, criada, eventos)


def periodo(dias: int | None) -> Periodo:
    return Periodo(AGORA - timedelta(days=dias) if dias else None, AGORA, "x")


def test_r1_conta_pela_data_do_merge() -> None:
    specs = [entregue("SPEC-001", dia(2)), entregue("SPEC-002", dia(10)), entregue("SPEC-003", dia(20))]
    assert montar_relatorio(specs, periodo(30), AGORA)["numeros"]["entregues"] == 3
    r = montar_relatorio(specs, periodo(7), AGORA)
    assert r["numeros"]["entregues"] == 1 and [s["id"] for s in r["specs"]] == ["SPEC-001"]
    assert r["numeros"]["prs"] == {"abertos": 1, "mergeados": 1, "fechados": 0, "ainda_abertos": 0}


def test_specs_abertas_contam_pela_criacao() -> None:
    aberta = entrada("SPEC-004", dia(1), [], pr_status=None)
    r = montar_relatorio([entregue("SPEC-001", dia(20)), aberta], periodo(7), AGORA)
    assert r["numeros"]["abertas"] == 1 and r["numeros"]["entregues"] == 0


def test_r2_primeira_revisao() -> None:
    specs = [
        entregue("SPEC-001", dia(1), revisoes=("pedir_mudancas", "aprovar")),
        entregue("SPEC-002", dia(2), revisoes=("aprovar",)),
    ]
    pr = montar_relatorio(specs, periodo(30), AGORA)["numeros"]["primeira_revisao"]
    assert pr == {"aprovadas": 1, "com_revisao": 2, "fracao": 0.5}
    assert {s["id"]: s["revisoes"] for s in montar_relatorio(specs, periodo(30), AGORA)["specs"]} == {
        "SPEC-001": 2,
        "SPEC-002": 1,
    }


def test_r3_pr_fechado_sem_merge_nao_e_entrega() -> None:
    fechada = entrada(
        "SPEC-005",
        dia(5),
        [ev(dia(4), "SPEC-005", status="pr_aberto"), ev(dia(3), "SPEC-005", status="arquivada")],
        pr_status="fechado",
    )
    ainda = entrada("SPEC-006", dia(2), [ev(dia(1), "SPEC-006", status="pr_aberto")], pr_status="aberto")
    n = montar_relatorio([fechada, ainda], periodo(30), AGORA)["numeros"]
    assert n["entregues"] == 0
    assert n["prs"] == {"abertos": 2, "mergeados": 0, "fechados": 1, "ainda_abertos": 1}


def test_r4_etapas_com_qa_somam_a_duracao() -> None:
    sid, criada = "SPEC-007", dia(1)
    marcos = [  # (horas desde a criação, status)
        (2, "concluida"), (2.25, "em_qa"), (3, "em_andamento"), (4, "concluida"), (4.25, "em_qa"), (4.75, "pr_aberto"),
        (4.8, "em_revisao"), (5.5, "aprovada"), (5.6, "aguardando_dono"), (6, "mergeada"), (6, "arquivada"),
    ]  # fmt: skip
    e = entrada(sid, criada, [ev(criada + timedelta(hours=h), sid, status=s) for h, s in marcos])
    tempos = tempo_por_etapa(e, criada + timedelta(hours=6))
    assert tempos["QA"] == pytest.approx(0.75 * 3600 + 0.5 * 3600)
    assert tempos["Tarefas em andamento"] == pytest.approx(3 * 3600)
    assert tempos["Aguardando o dono"] == pytest.approx(0.4 * 3600)
    assert sum(tempos.values()) == pytest.approx(6 * 3600)
    r = montar_relatorio([e], periodo(7), AGORA)
    assert sum(x["media_s"] for x in r["etapas"]) == pytest.approx(r["specs"][0]["duracao_s"], abs=5)
    assert r["etapas"][0]["nome"] == "Tarefas em andamento"


def test_mediana_custo_e_semanas() -> None:
    specs = [entregue("SPEC-001", dia(1), horas=2), entregue("SPEC-002", dia(9), horas=10)]
    specs.append(entrada("SPEC-003", dia(3, -4), [ev(dia(3), "SPEC-003", status="mergeada")], custo=0.5))
    r = montar_relatorio(specs, periodo(14), AGORA)
    n = r["numeros"]
    assert (
        n["mediana_s"] == 4 * 3600
        and n["custo_usd"] == 0.5
        and n["custo_por_spec_usd"] == pytest.approx(0.5 / 3, abs=1e-6)
    )
    assert [s["inicio"] for s in r["semanas"]] == ["2026-12-07", "2026-12-14", "2026-12-21"]
    assert [s["mergeados"] for s in r["semanas"]] == [0, 1, 2]


def test_r6_fabrica_vazia() -> None:
    r = montar_relatorio([], periodo(None), AGORA)
    assert r["specs"] == [] and r["semanas"] == [] and r["etapas"] == []
    assert r["numeros"]["mediana_s"] is None and r["numeros"]["primeira_revisao"]["fracao"] is None


def test_spec_antiga_sem_evento_de_merge_entra_pela_situacao_do_pr() -> None:
    antiga = entrada("SPEC-008", dia(3), [ev(dia(2), "SPEC-008", "tarefa", tarefa="T-01", acao="criada")])
    assert montar_relatorio([antiga], periodo(7), AGORA)["numeros"]["entregues"] == 1


def test_periodo_de() -> None:
    assert periodo_de(None, None, AGORA) == Periodo(None, AGORA, "tudo")
    p = periodo_de("30d", None, AGORA)
    assert p.desde == AGORA - timedelta(days=30) and p.rotulo == "últimos 30 dias"
    p = periodo_de("2026-12-01", "2026-12-10", AGORA)
    assert p.desde is not None and p.desde.day == 1 and p.ate.day == 10 and p.ate.hour == 23
    with pytest.raises(ValueError, match="data inválida"):
        periodo_de("ontem", None, AGORA)
    with pytest.raises(ValueError, match="depois do fim"):
        periodo_de("2026-12-10", "2026-12-01", AGORA)


def test_csv_e_markdown() -> None:
    specs = [
        entregue("SPEC-001", dia(1), horas=2),
        entregue("SPEC-002", dia(2), revisoes=("pedir_mudancas", "aprovar")),
    ]
    r = montar_relatorio(specs, periodo(7), AGORA)
    linhas = csv_do_relatorio(r).splitlines()
    assert linhas[0].split(",") == list(COLUNAS_CSV) and len(linhas) == 3
    assert linhas[1].startswith("SPEC-001,Spec SPEC-001,") and linhas[1].endswith(",https://github.com/o/r/pull/1")
    md = markdown_do_relatorio(r, "loja")
    assert md.startswith("# Relatório de entregas · loja") and "- Specs entregues: 2" in md
    assert "Aprovados na 1ª revisão: 50% (1 de 2)" in md and "[#1](<https://github.com/o/r/pull/1>)" in md
    assert "Nenhuma spec entregue" in markdown_do_relatorio(montar_relatorio([], periodo(7), AGORA))


def test_semanas_com_eventos_em_outro_fuso() -> None:
    """Merge gravado em UTC cai na semana certa de um período em -03:00 (antes, sumia do gráfico)."""
    brasil = timezone(timedelta(hours=-3))
    agora = AGORA.astimezone(brasil)
    e = entregue("SPEC-001", datetime(2026, 12, 14, 10, 0, tzinfo=UTC))
    r = montar_relatorio([e], Periodo(agora - timedelta(days=14), agora, "x"), agora)
    assert {s["inicio"]: s["mergeados"] for s in r["semanas"]}["2026-12-14"] == 1


def test_pr_fechado_de_spec_reaberta_nao_conta_como_fechado_agora() -> None:
    reaberta = entrada("SPEC-005", dia(40), [ev(dia(39), "SPEC-005", status="pr_aberto")], pr_status="fechado")
    reaberta = replace(reaberta, spec=replace(reaberta.spec, status=StatusSpec.EM_ANDAMENTO))
    assert montar_relatorio([reaberta], periodo(7), AGORA)["numeros"]["prs"]["fechados"] == 0


def test_spec_com_dado_estragado_sai_sozinha() -> None:
    boa = entregue("SPEC-001", dia(1))
    estragada = entregue("SPEC-002", dia(2))
    estragada = replace(estragada, eventos=[*estragada.eventos, {"tipo": "spec", "em": "ontem", "status": "x"}])
    r = montar_relatorio([boa, estragada], periodo(7), AGORA)
    assert [s["id"] for s in r["specs"]] == ["SPEC-001"] and r["ignoradas"] == ["SPEC-002"]


def test_titulos_nao_viram_formula_nem_markdown_ativo() -> None:
    e = entregue("SPEC-001", dia(1))
    e = replace(e, spec=replace(e.spec, titulo='=HYPERLINK("http://x") ![p](http://t/p.png) a|b'))
    r = montar_relatorio([e], periodo(7), AGORA)
    assert csv_do_relatorio(r).splitlines()[1].split(",", 2)[1].startswith("\"'=HYPERLINK")
    md = markdown_do_relatorio(r)
    assert "![p](" not in md and "\\!\\[p\\]" in md and "a\\|b" in md


def test_periodo_limites() -> None:
    p = periodo_de("2026-12-01", "2026-12-10", AGORA)
    assert p.contem(p.ate.replace(microsecond=999999)) and p.rotulo == ""
    assert periodo_de("1d", None, AGORA).rotulo == "último dia"
    assert periodo_de("24h", None, AGORA).rotulo == "últimas 24 horas"
    with pytest.raises(ValueError, match="longo demais"):
        periodo_de("999999999d", None, AGORA)


def test_compara_com_o_periodo_anterior_de_mesmo_tamanho() -> None:
    specs = [entregue("SPEC-001", dia(2)), entregue("SPEC-002", dia(9)), entregue("SPEC-003", dia(12))]
    r = montar_relatorio(specs, periodo(7), AGORA)
    a = r["anterior"]
    assert datetime.fromisoformat(a["desde"]) == AGORA - timedelta(days=14)
    assert datetime.fromisoformat(a["ate"]) < AGORA - timedelta(days=7)
    assert (r["numeros"]["entregues"], a["numeros"]["entregues"]) == (1, 2)
    assert "Período anterior (10/12/2026 a 17/12/2026): 2 spec(s) entregue(s)" in markdown_do_relatorio(r)


def test_tudo_nao_tem_periodo_anterior() -> None:
    r = montar_relatorio([entregue("SPEC-001", dia(2))], periodo(None), AGORA)
    assert r["anterior"] is None and "Período anterior" not in markdown_do_relatorio(r)


def test_merge_na_fronteira_conta_so_no_periodo_atual() -> None:
    inicio = AGORA - timedelta(days=7)
    r = montar_relatorio([entregue("SPEC-001", inicio)], periodo(7), AGORA)
    assert (r["numeros"]["entregues"], r["anterior"]["numeros"]["entregues"]) == (1, 0)


# ---------- ciclos do PR ----------

PR_A, PR_B = "https://github.com/o/r/pull/1", "https://github.com/o/r/pull/2"


def _prs(eventos: list[dict[str, Any]]) -> Any:
    e = entrada("SPEC-001", dia(20), eventos, pr_status="mergeado")
    return montar_relatorio([e], periodo(30), AGORA)["numeros"]["prs"]


def test_voltar_a_revisao_com_o_mesmo_pr_nao_e_abertura_nova() -> None:
    eventos = [
        ev(dia(10), "SPEC-001", status="pr_aberto", pr=PR_A),
        ev(dia(9), "SPEC-001", status="mudancas_pedidas", pr=PR_A),
        ev(dia(8), "SPEC-001", status="pr_aberto", pr=PR_A),
        ev(dia(7), "SPEC-001", status="mergeada", pr=PR_A),
        ev(dia(7), "SPEC-001", status="arquivada", pr=PR_A),
    ]
    assert (_prs(eventos)["abertos"], _prs(eventos)["fechados"]) == (1, 0)


def test_pr_fechado_e_reaberto_conta_duas_aberturas_e_um_fechamento() -> None:
    eventos = [
        ev(dia(10), "SPEC-001", status="pr_aberto", pr=PR_A),
        ev(dia(9), "SPEC-001", status="arquivada", pr=PR_A),
        ev(dia(8), "SPEC-001", status="pr_aberto", pr=PR_A),
        ev(dia(7), "SPEC-001", status="mergeada", pr=PR_A),
    ]
    assert (_prs(eventos)["abertos"], _prs(eventos)["fechados"]) == (2, 1)


def test_pr_substituido_por_outro_conta_as_duas_aberturas() -> None:
    eventos = [
        ev(dia(10), "SPEC-001", status="pr_aberto", pr=PR_A),
        ev(dia(8), "SPEC-001", status="pr_aberto", pr=PR_B),
        ev(dia(7), "SPEC-001", status="mergeada", pr=PR_B),
    ]
    assert _prs(eventos)["abertos"] == 2


# ---------- fuso de quem pede ----------


def test_data_sem_hora_usa_o_fuso_de_quem_pede() -> None:
    sp = ZoneInfo("America/Sao_Paulo")
    p = periodo_de("2026-12-01", "2026-12-10", AGORA, sp)
    assert p.desde == datetime(2026, 12, 1, tzinfo=sp) and p.desde.astimezone(UTC).hour == 3
    assert p.ate == datetime(2026, 12, 10, 23, 59, 59, 999999, tzinfo=sp)


def test_semanas_no_fuso_de_quem_pede() -> None:
    # domingo 27/12 às 01:00 UTC ainda é sábado 26/12 em São Paulo: fica na semana de 21/12
    merge = datetime(2026, 12, 27, 1, 0, tzinfo=UTC)
    agora = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    p = periodo_de("30d", None, agora, ZoneInfo("America/Sao_Paulo"))
    semanas = montar_relatorio([entregue("SPEC-001", merge)], p, agora)["semanas"]
    assert [s["inicio"] for s in semanas if s["mergeados"]] == ["2026-12-21"]
