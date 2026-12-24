"""Relatório de entregas: quanto a fábrica entregou num período — specs, pull requests, primeira revisão, tempo
(e onde ele vai) e custo, com a lista das specs entregues.

`montar_relatorio` é pura; `ler_relatorio` lê os arquivos da fábrica (cada linha do tempo uma vez, os traces uma
vez só) e a chama. Os números de cada spec vêm de `montar_lineage`: a tabela do relatório e a página do Lineage
mostram o mesmo número.
"""

from __future__ import annotations

import csv
import io
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from dark_factory.admin.lineage import EntradaLineage, entrada_da_spec, montar_lineage, numero_do_pr
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.linha_do_tempo import spans_por_spec
from dark_factory.telemetry.metricas import intervalo

ETAPAS: tuple[tuple[str, frozenset[str]], ...] = (
    ("Tarefas em andamento", frozenset({"rascunho", "em_andamento", "travada"})),
    ("Sincronização e PR", frozenset({"concluida", "aprovada"})),
    ("QA", frozenset({"em_qa"})),
    ("Revisão do PR", frozenset({"pr_aberto", "em_revisao", "mudancas_pedidas"})),
    ("Aguardando o dono", frozenset({"aguardando_dono", "aguardando_politica"})),
)
"""Cada status da spec conta para uma etapa. O que não está aqui (mergeada, arquivada) não conta: é depois do merge."""
MAX_SEMANAS = 26
COLUNAS_CSV = (
    "spec", "titulo", "entregue_em", "tarefas", "commits", "devolucoes", "revisoes_pr", "demanda_merge_h",
    "custo_usd", "pr",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Periodo:
    desde: datetime | None
    """None: desde o começo."""
    ate: datetime
    rotulo: str

    def contem(self, quando: datetime | None) -> bool:
        return quando is not None and (self.desde is None or quando >= self.desde) and quando <= self.ate


def periodo_de(desde: str | None, ate: str | None, agora: datetime) -> Periodo:
    """`desde`: 7d, 30d, 90d (como nas Métricas), uma data ISO, ou vazio para tudo. `ate`: data ISO ou agora.
    `ValueError` com a explicação se algum não fizer sentido."""
    fim = _data(ate, fim_do_dia=True) if ate else agora
    if not desde:
        return Periodo(None, fim, "tudo")
    if desde[-1:].lower() in "dhm" and desde[:-1].isdigit():
        inicio = intervalo(desde, fim)
        assert inicio is not None
        return Periodo(inicio, fim, f"últimos {desde[:-1]} dias" if desde.endswith("d") else f"últimas {desde}")
    inicio = _data(desde, fim_do_dia=False)
    if inicio > fim:
        raise ValueError("o início do período vem depois do fim")
    return Periodo(inicio, fim, f"{inicio:%d/%m/%Y} a {fim:%d/%m/%Y}")


def _data(texto: str, fim_do_dia: bool) -> datetime:
    try:
        d = datetime.fromisoformat(texto)
    except ValueError:
        raise ValueError(f"data inválida: {texto!r} (use AAAA-MM-DD)") from None
    if len(texto) <= 10 and fim_do_dia:
        d = d.replace(hour=23, minute=59, second=59)
    return d if d.tzinfo else d.astimezone()


def ler_relatorio(store: FactoryStore, periodo: Periodo, agora: datetime) -> dict[str, Any]:
    spans = spans_por_spec(store.runtime)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    entradas = [entrada_da_spec(store, s, spans.get(s.id, []), nomes) for s in store.listar_specs()]
    return montar_relatorio(entradas, periodo, agora)


# ---------- agregação ----------


@dataclass(frozen=True, slots=True)
class _Marcos:
    """Quando cada coisa aconteceu numa spec, pelos eventos `spec` da linha do tempo."""

    entregue_em: datetime | None
    pr_aberto_em: datetime | None
    pr_fechado_em: datetime | None


def montar_relatorio(entradas: Sequence[EntradaLineage], periodo: Periodo, agora: datetime) -> dict[str, Any]:
    linhas = []
    abertos: list[datetime] = []
    mergeados: list[datetime] = []
    fechados = 0
    for e in entradas:
        lineage = montar_lineage(e, agora)
        m = _marcos(e, lineage)
        if m.pr_aberto_em and periodo.contem(m.pr_aberto_em):
            abertos.append(m.pr_aberto_em)
        if periodo.contem(m.pr_fechado_em):
            fechados += 1
        if m.entregue_em and periodo.contem(m.entregue_em):
            mergeados.append(m.entregue_em)
            linhas.append(_linha(e, lineage, m.entregue_em))
    linhas.sort(key=lambda x: x["entregue_em"], reverse=True)
    entregues = {x["id"] for x in linhas}
    por_spec = [e for e in entradas if e.spec.id in entregues]
    return {
        "periodo": {
            "desde": periodo.desde.isoformat() if periodo.desde else None,
            "ate": periodo.ate.isoformat(),
            "rotulo": periodo.rotulo,
        },
        "gerado_em": agora.isoformat(),
        "numeros": _numeros(entradas, linhas, periodo, len(abertos), fechados, por_spec),
        "semanas": _semanas(abertos, mergeados, periodo),
        "etapas": _etapas(por_spec, {x["id"]: x["entregue_em"] for x in linhas}),
        "specs": linhas,
    }


def _marcos(e: EntradaLineage, lineage: dict[str, Any]) -> _Marcos:
    def primeiro(status: str) -> datetime | None:
        ev = next((ev for ev in e.eventos if ev["tipo"] == "spec" and ev.get("status") == status), None)
        return datetime.fromisoformat(ev["em"]) if ev else None

    entregue = primeiro("mergeada")
    if entregue is None and e.spec.pr.status == "mergeado":
        entregue = datetime.fromisoformat(lineage["fim"])  # spec antiga, sem o evento: o último evento dela
    fechado = (
        (primeiro("arquivada") or datetime.fromisoformat(lineage["fim"])) if e.spec.pr.status == "fechado" else None
    )
    return _Marcos(entregue, primeiro("pr_aberto"), fechado)


def _linha(e: EntradaLineage, lineage: dict[str, Any], entregue_em: datetime) -> dict[str, Any]:
    n = lineage["numeros"]
    return {
        "id": e.spec.id,
        "titulo": e.spec.titulo,
        "entregue_em": entregue_em.isoformat(),
        "tarefas": n["tarefas"]["trabalho"],
        "commits": n["commits"]["vigentes"],
        "devolucoes": n["devolucoes"]["total"],
        "revisoes": n["revisoes"]["total"],
        "duracao_s": round(n["duracao_s"]),
        "custo_usd": n["custo"]["total_usd"],
        "pr": {"url": e.spec.pr.url, "numero": numero_do_pr(e.spec.pr.url)},
    }


def _numeros(
    entradas: Sequence[EntradaLineage],
    linhas: Sequence[dict[str, Any]],
    periodo: Periodo,
    abertos: int,
    fechados: int,
    por_spec: Sequence[EntradaLineage],
) -> dict[str, Any]:
    revisadas = [r for r in (_primeira_revisao(e) for e in por_spec) if r is not None]
    aprovadas = sum(1 for r in revisadas if r == "aprovar")
    custo = round(sum(x["custo_usd"] for x in linhas), 6)
    return {
        "entregues": len(linhas),
        "abertas": sum(1 for e in entradas if periodo.contem(e.spec.criada_em)),
        "prs": {
            "abertos": abertos,
            "mergeados": len(linhas),
            "fechados": fechados,
            "ainda_abertos": sum(1 for e in entradas if e.spec.pr.status == "aberto"),
        },
        "primeira_revisao": {
            "aprovadas": aprovadas,
            "com_revisao": len(revisadas),
            "fracao": round(aprovadas / len(revisadas), 4) if revisadas else None,
        },
        "mediana_s": round(statistics.median(x["duracao_s"] for x in linhas)) if linhas else None,
        "custo_usd": custo,
        "custo_por_spec_usd": round(custo / len(linhas), 6) if linhas else None,
    }


def _primeira_revisao(e: EntradaLineage) -> str | None:
    return next((str(ev.get("decisao")) for ev in e.eventos if ev["tipo"] == "revisao"), None)


def _semanas(abertos: Sequence[datetime], mergeados: Sequence[datetime], periodo: Periodo) -> list[dict[str, Any]]:
    """PRs abertos e mergeados por semana (segunda a domingo), até as últimas `MAX_SEMANAS`."""
    datas = [*abertos, *mergeados]
    if periodo.desde is None and not datas:
        return []
    inicio = _segunda(periodo.desde or min(datas))
    fim = _segunda(periodo.ate)
    semanas: list[datetime] = []
    while inicio <= fim:
        semanas.append(inicio)
        inicio += timedelta(days=7)
    semanas = semanas[-MAX_SEMANAS:]

    def contar(lista: Sequence[datetime], s: datetime) -> int:
        return sum(1 for d in lista if _segunda(d) == s)

    return [
        {"inicio": s.date().isoformat(), "abertos": contar(abertos, s), "mergeados": contar(mergeados, s)}
        for s in semanas
    ]


def _segunda(d: datetime) -> datetime:
    return (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def _etapas(por_spec: Sequence[EntradaLineage], entregue_em: dict[str, str]) -> list[dict[str, Any]]:
    """Média por spec entregue do tempo em cada etapa. O intervalo demanda → merge é fatiado pelos eventos `spec`:
    o tempo entre um status e o próximo vai para a etapa do status; a soma é a duração da spec."""
    if not por_spec:
        return []
    soma = dict.fromkeys((nome for nome, _ in ETAPAS), 0.0)
    for e in por_spec:
        for nome, segundos in tempo_por_etapa(e, datetime.fromisoformat(entregue_em[e.spec.id])).items():
            soma[nome] += segundos
    total = sum(soma.values())
    medias = [
        {"nome": nome, "media_s": round(s / len(por_spec)), "fracao": round(s / total, 4) if total else 0.0}
        for nome, s in soma.items()
    ]
    return sorted(medias, key=lambda x: x["media_s"], reverse=True)


def tempo_por_etapa(e: EntradaLineage, fim: datetime) -> dict[str, float]:
    """Segundos em cada etapa, da criação da spec até `fim`. Antes do primeiro evento, a spec está nas tarefas."""
    etapa_do = {status: nome for nome, todos in ETAPAS for status in todos}
    tempos = dict.fromkeys((nome for nome, _ in ETAPAS), 0.0)
    status, desde = "em_andamento", e.spec.criada_em
    for ev in e.eventos:
        if ev["tipo"] != "spec":
            continue
        quando = min(datetime.fromisoformat(ev["em"]), fim)
        if status in etapa_do and quando > desde:
            tempos[etapa_do[status]] += (quando - desde).total_seconds()
        status, desde = str(ev.get("status")), max(quando, desde)
    if status in etapa_do and fim > desde:
        tempos[etapa_do[status]] += (fim - desde).total_seconds()
    return tempos


# ---------- exportação ----------


def csv_do_relatorio(d: dict[str, Any]) -> str:
    """Uma linha por spec entregue, com as colunas da tabela da tela."""
    saida = io.StringIO()
    escritor = csv.writer(saida, lineterminator="\n")
    escritor.writerow(COLUNAS_CSV)
    for s in d["specs"]:
        escritor.writerow(
            [
                s["id"],
                s["titulo"],
                s["entregue_em"],
                s["tarefas"],
                s["commits"],
                s["devolucoes"],
                s["revisoes"],
                round(s["duracao_s"] / 3600, 2),
                f"{s['custo_usd']:.4f}",
                s["pr"]["url"] or "",
            ]
        )
    return saida.getvalue()


def markdown_do_relatorio(d: dict[str, Any], fabrica: str = "") -> str:
    """O relatório inteiro em Markdown: período, números, onde o tempo vai e a tabela de specs entregues."""
    n, prs, rev = d["numeros"], d["numeros"]["prs"], d["numeros"]["primeira_revisao"]
    titulo = f"# Relatório de entregas{f' · {fabrica}' if fabrica else ''}"
    linhas = [titulo, "", f"Período: {_rotulo_do_periodo(d)}.", ""]
    if not d["specs"]:
        linhas.append("Nenhuma spec entregue no período.")
    primeira = (
        f"{round(rev['fracao'] * 100)}% ({rev['aprovadas']} de {rev['com_revisao']})" if rev["com_revisao"] else "—"
    )
    linhas += [
        "## Números",
        "",
        f"- Specs entregues: {n['entregues']} (abertas no período: {n['abertas']})",
        f"- PRs: {prs['abertos']} abertos, {prs['mergeados']} mergeados, {prs['fechados']} fechados sem merge"
        f" ({prs['ainda_abertos']} ainda aberto(s))",
        f"- Aprovados na 1ª revisão: {primeira}",
        f"- Demanda → merge (mediana): {duracao(n['mediana_s']) if n['mediana_s'] is not None else '—'}",
        f"- Custo das entregues: {_usd(n['custo_usd'])}"
        + (f" ({_usd(n['custo_por_spec_usd'])} por spec)" if n["custo_por_spec_usd"] is not None else ""),
    ]
    if d["etapas"]:
        linhas += ["", "## Onde o tempo das specs vai", "", "Média por spec entregue, da demanda ao merge.", ""]
        linhas += [f"- {e['nome']}: {duracao(e['media_s'])} ({round(e['fracao'] * 100)}%)" for e in d["etapas"]]
    if d["specs"]:
        linhas += [
            "",
            "## Specs entregues",
            "",
            "| Spec | Tarefas | Commits | Devoluções | Revisões do PR | Demanda → merge | Custo | PR |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for s in d["specs"]:
            pr = _pr_em_markdown(s["pr"])
            titulo_seguro = s["titulo"].replace("|", "\\|")
            linhas.append(
                f"| {s['id']} {titulo_seguro} | {s['tarefas']} | {s['commits']} | {s['devolucoes']} | {s['revisoes']}"
                f" | {duracao(s['duracao_s'])} | {_usd(s['custo_usd'])} | {pr} |"
            )
    return "\n".join(linhas) + "\n"


def _usd(valor: float) -> str:
    return f"US$ {valor:.2f}".replace(".", ",")


def _pr_em_markdown(pr: dict[str, Any]) -> str:
    """Link só para URL http(s); PR do host local (local://) fica como texto."""
    rotulo = f"#{pr['numero']}" if pr["numero"] else "PR"
    url = pr["url"] or ""
    if url.startswith(("http://", "https://")):
        return f"[{rotulo}]({url})"
    return rotulo if pr["numero"] else "—"


def _rotulo_do_periodo(d: dict[str, Any]) -> str:
    p = d["periodo"]
    ate = datetime.fromisoformat(p["ate"])
    if p["desde"] is None:
        return f"tudo, até {ate:%d/%m/%Y}"
    return f"{p['rotulo']} ({datetime.fromisoformat(p['desde']):%d/%m/%Y} a {ate:%d/%m/%Y})"


def duracao(segundos: float) -> str:
    minutos = round(segundos / 60)
    horas = minutos // 60
    if horas >= 24:
        return f"{horas // 24} d {horas % 24} h"
    return f"{horas} h {minutos % 60:02d}" if horas else f"{minutos} min"
