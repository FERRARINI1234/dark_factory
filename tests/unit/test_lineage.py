"""Lineage da spec: agregação pura sobre a linha do tempo, as tarefas e os traces."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from dark_factory.admin.lineage import AVISO_ANTIGA, EntradaLineage, montar_lineage, texto_do_lineage
from dark_factory.domain.models import PullRequest, Spec, StatusSpec, StatusTarefa, Tarefa
from dark_factory.host_svc.base import url_do_commit
from tests.support.equipe import DIEGO, OTTO

INICIO = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
AGORA = INICIO + timedelta(hours=8)
PR = "https://github.com/o/r/pull/18"


def em(minutos: float) -> str:
    return (INICIO + timedelta(minutes=minutos)).isoformat()


def spec(status: StatusSpec = StatusSpec.EM_ANDAMENTO) -> Spec:
    return Spec("SPEC-012", "Exportar <b>CSV</b>", status, None, None, INICIO, "spec-012", pr=PullRequest(PR))


def tarefa(tid: str, status: StatusTarefa = StatusTarefa.DONE, **campos: Any) -> Tarefa:
    return replace(Tarefa(tid, "SPEC-012", f"Tarefa {tid}", status, responsavel=DIEGO), **campos)


def ev_tarefa(minutos: float, tid: str, acao: str, status: str = "doing") -> dict[str, Any]:
    return {"tipo": "tarefa", "em": em(minutos), "spec": "SPEC-012", "tarefa": tid, "acao": acao, "status": status}


def c(sha: str, tid: str, mais: int = 10, menos: int = 2) -> dict[str, Any]:
    return {
        "sha": sha,
        "tarefa": tid,
        "mensagem": f"{tid}: x",
        "autor": "Sofia",
        "adicionadas": mais,
        "removidas": menos,
        "arquivos": ["a.py"],
    }


def ev_commit(minutos: float, acao: str, commits: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"tipo": "commit", "em": em(minutos), "spec": "SPEC-012", "acao": acao, "commits": commits, **extra}


def ev_gate(minutos: float, tid: str | None, ok: bool) -> dict[str, Any]:
    return {"tipo": "gate", "em": em(minutos), "spec": "SPEC-012", "tarefa": tid, "rotulo": "integracao", "ok": ok}


def montar(eventos: list[dict[str, Any]], tarefas: list[Tarefa] | None = None, **campos: Any) -> dict[str, Any]:
    entrada = EntradaLineage(
        spec=spec(),
        tarefas=tarefas if tarefas is not None else [tarefa("T-01")],
        eventos=eventos,
        spans=[],
        nomes={DIEGO: "Diego", OTTO: "Otto"},
    )
    return montar_lineage(replace(entrada, **campos), AGORA)


def test_devolucao_entre_tentativas_e_marcas_na_ordem() -> None:
    """L2: criada → tentativa → devolvida → tentativa → commit integrado. A 1ª tentativa foi devolvida e fica na
    lista como substituída; a 2ª virou o squash e aparece só como marca na tarefa."""
    eventos = [
        ev_tarefa(0, "T-01", "criada", "todo"),
        ev_commit(30, "tentativa", [c("aaa1111", "T-01")], tarefa="T-01"),
        ev_tarefa(31, "T-01", "devolvida"),
        ev_commit(60, "tentativa", [c("bbb2222", "T-01")], tarefa="T-01"),
        ev_gate(61, "T-01", True),
        ev_commit(62, "integrado", [c("ccc3333", "T-01")], tarefa="T-01"),
    ]
    d = montar(eventos)
    (t,) = d["tarefas"]
    assert [m["tipo"] for m in t["marcas"]] == ["criada", "tentativa", "devolvida", "tentativa", "gate_ok", "commit"]
    assert t["resumo"] == "1 commit(s) · devolvida 1x"
    assert d["numeros"]["devolucoes"] == {"total": 1, "tarefas": ["T-01"]}
    situacao = {x["sha"]: (x["situacao"], x["motivo"]) for x in d["commits"]}
    assert situacao == {"aaa1111": ("substituido", "tentativa devolvida"), "ccc3333": ("vigente", None)}
    assert d["numeros"]["commits"] == {"vigentes": 1, "substituidos": 1, "adicionadas": 10, "removidas": 2}
    assert [m["sha"] for m in t["marcas"] if m["tipo"] == "tentativa"] == ["aaa1111", "bbb2222"]


def test_gate_que_falhou_e_gate_interrompido() -> None:
    """L3: falha conta; interrompido conta à parte e não é falha."""
    eventos = [
        ev_gate(10, "T-01", False),
        {
            "tipo": "gate_abortado",
            "em": em(11),
            "spec": "SPEC-012",
            "tarefa": "T-01",
            "rotulo": "integracao",
            "erro": "CancelledError: ",
        },
        ev_gate(20, "T-01", True),
        ev_gate(30, None, True),
    ]
    d = montar(eventos)
    assert d["numeros"]["gates"] == {"ok": 2, "falhou": 1, "abortado": 1}
    assert [m["tipo"] for m in d["tarefas"][0]["marcas"]] == ["gate_falhou", "gate_abortado", "gate_ok"]


def test_rebase_troca_os_shas_e_o_merge_fecha_a_spec() -> None:
    eventos = [
        ev_commit(10, "integrado", [c("aaa", "T-01")], tarefa="T-01"),
        ev_commit(20, "integrado", [c("bbb", "T-02")], tarefa="T-02"),
        ev_commit(30, "sincronizado", [c("aaa2", "T-01"), c("bbb2", "T-02")]),
        {"tipo": "spec", "em": em(40), "spec": "SPEC-012", "status": "pr_aberto", "pr": PR},
        {"tipo": "revisao", "em": em(50), "spec": "SPEC-012", "decisao": "pedir_mudancas", "revisor": OTTO},
        {"tipo": "revisao", "em": em(60), "spec": "SPEC-012", "decisao": "aprovar", "revisor": OTTO},
        ev_commit(70, "mergeado", [c("aaa2", "T-01"), c("bbb2", "T-02")], merge_sha="mmm9999"),
        {"tipo": "spec", "em": em(70), "spec": "SPEC-012", "status": "mergeada", "pr": PR},
    ]
    d = montar(eventos, [tarefa("T-01"), tarefa("T-02")], spec=spec(StatusSpec.ARQUIVADA))
    vigentes = [x["sha"] for x in d["commits"] if x["situacao"] == "vigente"]
    assert vigentes == ["aaa2", "bbb2"]
    assert {x["motivo"] for x in d["commits"] if x["situacao"] == "substituido"} == {"reescrito na sincronização"}
    assert d["commits"][2]["url"] == "https://github.com/o/r/commit/aaa2" and d["commits"][0]["url"] is None
    assert d["merge_sha"] == "mmm9999" and d["encerrada"] and d["numeros"]["duracao_s"] == 70 * 60
    assert [et["nome"] for et in d["etapas"]] == ["Demanda", "Sincronização", "PR #18", "Revisão", "Merge"]
    revisao = d["etapas"][3]
    assert revisao["nota"] == "1 pedido(s) de mudança" and revisao["alerta"]
    assert d["etapas"][-1]["nota"] == "mmm9999"[:7]


def test_spec_em_andamento_dura_ate_agora() -> None:
    """L5."""
    d = montar([ev_tarefa(5, "T-01", "criada", "todo")], [tarefa("T-01", StatusTarefa.DOING)])
    assert not d["encerrada"] and d["fim"] == AGORA.isoformat() and d["numeros"]["duracao_s"] == 8 * 3600
    assert d["aviso"] is None


def test_spec_antiga_sem_commits_registrados_avisa() -> None:
    """L6: tarefa feita e nenhum evento commit: aviso, e o resto completo."""
    d = montar([ev_tarefa(5, "T-01", "criada", "todo"), ev_tarefa(50, "T-01", "integrada", "done")])
    assert d["aviso"] == AVISO_ANTIGA and d["commits"] == [] and d["numeros"]["tarefas"]["trabalho"] == 1


def test_tentativa_ainda_em_revisao_fica_pendente() -> None:
    d = montar([ev_commit(10, "tentativa", [c("aaa", "T-01")], tarefa="T-01")], [tarefa("T-01", StatusTarefa.DOING)])
    assert d["commits"][0]["situacao"] == "pendente"


def test_custo_por_tarefa_soma_o_total() -> None:
    spans = [
        {"em": em(1), "tarefa": "T-01", "custo_usd": 0.3},
        {"em": em(2), "tarefa": "T-02", "custo_usd": 0.6},
        {"em": em(3), "custo_usd": 0.1},
    ]
    d = montar([], [tarefa("T-01"), tarefa("T-02")], spans=spans)
    custo = d["numeros"]["custo"]
    assert custo["total_usd"] == 1.0 and custo["sem_tarefa_usd"] == 0.1
    assert custo["maior"]["tarefa"] == "T-02" and round(custo["maior"]["fracao"], 2) == 0.6
    assert round(sum(t["custo_usd"] for t in d["tarefas"]) + custo["sem_tarefa_usd"], 6) == custo["total_usd"]


def test_etapas_de_tarefas_sincronizacao_com_conflito_qa_e_dono() -> None:
    tarefas = [tarefa("T-01"), tarefa("T-02", responsavel=OTTO), tarefa("T-03", sistema="sincronizacao")]
    eventos = [
        ev_tarefa(5, "T-01", "criada", "todo"),
        ev_tarefa(90, "T-02", "integrada", "done"),
        {"tipo": "qa", "em": em(100), "spec": "SPEC-012", "decisao": "reprovar", "motivos": ["x"]},
        {"tipo": "qa", "em": em(110), "spec": "SPEC-012", "decisao": "aprovar"},
        {"tipo": "aprovacao", "em": em(120), "spec": "SPEC-012", "decisao": "aprovar"},
    ]
    nomes = [(et["nome"], et["nota"], et["alerta"]) for et in montar(eventos, tarefas)["etapas"]]
    assert nomes == [
        ("Demanda", "", False),
        ("Tarefas", "2 tarefa(s), 2 persona(s)", False),
        ("Sincronização", "conflito resolvido", True),
        ("QA", "reprovada 1x, depois aprovar", True),
        ("Dono", "aprovou", False),
    ]


def test_texto_resume_numeros_tarefas_e_commits() -> None:
    eventos = [
        ev_commit(30, "tentativa", [c("aaa1111", "T-01")], tarefa="T-01"),
        ev_tarefa(31, "T-01", "devolvida"),
        ev_commit(62, "integrado", [c("ccc3333", "T-01")], tarefa="T-01"),
    ]
    texto = texto_do_lineage(montar(eventos))
    assert "SPEC-012 · Exportar <b>CSV</b>" in texto and "Commits: 1 (+10 -2), 1 substituído(s)" in texto
    assert "aaa1111 T-01 T-01: x (+10 -2) [substituído: tentativa devolvida]" in texto
    assert "Duração: 8 h 00 (em andamento)" in texto


def test_url_do_commit_por_host() -> None:
    assert url_do_commit(PR, "abc") == "https://github.com/o/r/commit/abc"
    azure = "https://dev.azure.com/org/proj/_git/repo/pullrequest/7"
    assert url_do_commit(azure, "abc") == "https://dev.azure.com/org/proj/_git/repo/commit/abc"
    assert url_do_commit("local://pr/1", "abc") is None and url_do_commit(None, "abc") is None


def test_tentativa_que_aponta_para_commit_vigente_nao_some_da_lista() -> None:
    """Se uma tentativa registrada for o próprio commit integrado de outra tarefa, ele continua vigente e visível."""
    eventos = [
        ev_commit(10, "integrado", [c("aaa", "T-01")], tarefa="T-01"),
        ev_commit(20, "tentativa", [c("aaa", "T-02")], tarefa="T-02"),
        ev_commit(30, "integrado", [c("bbb", "T-02")], tarefa="T-02"),
    ]
    d = montar(eventos, [tarefa("T-01"), tarefa("T-02")])
    assert [(x["sha"], x["situacao"]) for x in d["commits"]] == [("aaa", "vigente"), ("bbb", "vigente")]


def test_nova_tentativa_sem_devolucao_tem_motivo() -> None:
    eventos = [
        ev_commit(10, "tentativa", [c("aaa", "T-01")], tarefa="T-01"),
        ev_commit(20, "tentativa", [c("bbb", "T-01")], tarefa="T-01"),
    ]
    d = montar(eventos, [tarefa("T-01", StatusTarefa.DOING)])
    assert [(x["situacao"], x["motivo"]) for x in d["commits"]] == [
        ("substituido", "nova tentativa"),
        ("pendente", None),
    ]


def test_spec_antiga_com_tarefa_de_sincronizacao_e_sem_eventos_nao_quebra() -> None:
    d = montar([], [tarefa("T-01"), tarefa("T-02", sistema="sincronizacao")])
    assert [et["nome"] for et in d["etapas"]] == ["Demanda"] and d["aviso"] == AVISO_ANTIGA


def test_rastro_liga_tarefa_ao_commit_e_ao_pr() -> None:
    eventos = [
        ev_commit(10, "tentativa", [c("aaa1111", "T-01")], tarefa="T-01"),
        ev_tarefa(20, "T-01", "devolvida"),
        ev_commit(30, "integrado", [c("bbb2222", "T-01")], tarefa="T-01"),
        ev_commit(40, "integrado", [c("ccc3333", "T-02")], tarefa="T-02"),
        ev_commit(50, "sincronizado", [c("ddd4444", "T-01"), c("eee5555", "T-02")]),
        ev_commit(60, "tentativa", [c("fff6666", "T-03")], tarefa="T-03"),
    ]
    tarefas = [tarefa("T-01"), tarefa("T-02"), tarefa("T-03", StatusTarefa.DOING), tarefa("T-04", StatusTarefa.TODO)]
    tarefas.append(tarefa("T-05", sistema="sincronizacao"))
    r = montar(eventos, tarefas)["rastro"]
    assert r["pr"] == {"url": PR, "numero": "18", "status": None}
    assert [(t["id"], [x["curto"] for x in t["commits"]], t["devolucoes"]) for t in r["tarefas"]] == [
        ("T-01", ["ddd4444"], 1),
        ("T-02", ["eee5555"], 0),
        ("T-03", ["fff6666"], 0),
        ("T-04", [], 0),
    ]
    assert r["tarefas"][2]["commits"][0]["situacao"] == "pendente"
    assert "└─ PR #18" in texto_do_lineage(montar(eventos, tarefas))
