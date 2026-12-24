"""Relatório de entregas: quanto a fábrica entregou num período — specs, pull requests, primeira revisão, tempo
(e onde ele vai) e custo, com a lista das specs entregues.

`montar_relatorio` é pura; `ler_relatorio` lê os arquivos da fábrica (cada linha do tempo uma vez, os traces uma
vez só) e a chama. Os números de cada spec vêm de `montar_lineage`: a tabela do relatório e a página do Lineage
mostram o mesmo número.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from dark_factory.admin.lineage import EntradaLineage, entrada_da_spec, fim_da_spec, numero_do_pr, numeros_da_spec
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
ETAPA_DO_STATUS = {status: nome for nome, todos in ETAPAS for status in todos}
UNIDADES = {
    "d": ("último dia", "últimos {} dias"),
    "h": ("última hora", "últimas {} horas"),
    "m": ("último minuto", "últimos {} minutos"),
}
log = logging.getLogger(__name__)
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


def periodo_de(desde: str | None, ate: str | None, agora: datetime, fuso: tzinfo | None = None) -> Periodo:
    """`desde`: 7d, 30d, 90d (como nas Métricas), uma data ISO, ou vazio para tudo. `ate`: data ISO ou agora.
    `fuso`: o de quem pede (a tela manda o do navegador); vale para as datas sem hora e para as semanas. Sem ele, o
    da máquina. `ValueError` com a explicação se algum não fizer sentido."""
    agora = agora.astimezone(fuso)
    fim = _data(ate, fim_do_dia=True, fuso=fuso) if ate else agora
    if not desde:
        return Periodo(None, fim, "tudo")
    numero, unidade = desde[:-1], desde[-1:].lower()
    if unidade in UNIDADES and numero.isdigit():
        try:
            inicio = intervalo(desde, fim)
        except OverflowError:
            raise ValueError(f"período longo demais: {desde!r}") from None
        assert inicio is not None
        um, varios = UNIDADES[unidade]
        return Periodo(inicio, fim, um if int(numero) == 1 else varios.format(int(numero)))
    inicio = _data(desde, fim_do_dia=False, fuso=fuso)
    if inicio > fim:
        raise ValueError("o início do período vem depois do fim")
    return Periodo(inicio, fim, "")


def _data(texto: str, fim_do_dia: bool, fuso: tzinfo | None = None) -> datetime:
    try:
        d = datetime.fromisoformat(texto)
        if len(texto) <= 10 and fim_do_dia:
            d = d.replace(hour=23, minute=59, second=59, microsecond=999999)
        if d.tzinfo:
            return d
        return d.replace(tzinfo=fuso) if fuso else d.astimezone()
    except (ValueError, OverflowError):
        raise ValueError(f"data inválida: {texto!r} (use AAAA-MM-DD)") from None


def ler_relatorio(store: FactoryStore, periodo: Periodo, agora: datetime) -> dict[str, Any]:
    spans = spans_por_spec(store.runtime)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    entradas = [entrada_da_spec(store, s, spans.get(s.id.upper(), []), nomes) for s in store.listar_specs()]
    return montar_relatorio(entradas, periodo, agora)


# ---------- agregação ----------


@dataclass(frozen=True, slots=True)
class _Marcos:
    """Quando cada coisa aconteceu numa spec, pelos eventos `spec` da linha do tempo."""

    entregue_em: datetime | None
    prs_abertos_em: tuple[datetime, ...]
    """Cada abertura de PR: a primeira, um PR novo (outra URL) ou o mesmo reaberto depois de fechado."""
    prs_fechados_em: tuple[datetime, ...]
    """Cada PR fechado sem merge."""


def montar_relatorio(entradas: Sequence[EntradaLineage], periodo: Periodo, agora: datetime) -> dict[str, Any]:
    """O relatório do período e, se ele tem começo, os números do período anterior de mesmo tamanho."""
    d = _montar(entradas, periodo, agora)
    anterior = periodo_anterior(periodo)
    d["anterior"] = (
        None
        if anterior is None
        else {
            "desde": anterior.desde.isoformat() if anterior.desde else None,
            "ate": anterior.ate.isoformat(),
            "numeros": _montar(entradas, anterior, agora)["numeros"],
        }
    )
    return d


def periodo_anterior(periodo: Periodo) -> Periodo | None:
    """O período de mesmo tamanho que termina logo antes deste começar. "Tudo" não tem anterior."""
    if periodo.desde is None:
        return None
    return Periodo(periodo.desde - (periodo.ate - periodo.desde), periodo.desde - timedelta(microseconds=1), "")


def _montar(entradas: Sequence[EntradaLineage], periodo: Periodo, agora: datetime) -> dict[str, Any]:
    entregues: list[tuple[EntradaLineage, datetime]] = []
    tempos: list[dict[str, float]] = []
    abertos: list[datetime] = []
    fechados = 0
    ignoradas: list[str] = []
    linhas = []
    for e in entradas:
        try:  # um evento ou um SPEC.md estragado tira só esta spec do relatório
            m = _marcos(e, agora)
            linha, tempo = None, None
            if m.entregue_em is not None and periodo.contem(m.entregue_em):
                linha, tempo = _linha(e, numeros_da_spec(e, agora), m.entregue_em), tempo_por_etapa(e, m.entregue_em)
        except (KeyError, TypeError, ValueError):
            log.warning("relatório: ignorei a %s", e.spec.id, exc_info=True)
            ignoradas.append(e.spec.id)
            continue
        abertos += [quando for quando in m.prs_abertos_em if periodo.contem(quando)]
        fechados += sum(periodo.contem(quando) for quando in m.prs_fechados_em)
        if linha is not None and tempo is not None and m.entregue_em is not None:
            entregues.append((e, m.entregue_em))
            linhas.append(linha)
            tempos.append(tempo)
    linhas.sort(key=lambda x: x["entregue_em"], reverse=True)
    por_spec = [e for e, _ in entregues]
    return {
        "periodo": {
            "desde": periodo.desde.isoformat() if periodo.desde else None,
            "ate": periodo.ate.isoformat(),
            "rotulo": periodo.rotulo,
        },
        "gerado_em": agora.isoformat(),
        "numeros": _numeros(entradas, linhas, periodo, len(abertos), fechados, por_spec),
        **_semanas(abertos, [quando for _, quando in entregues], periodo),
        "etapas": _etapas(tempos),
        "specs": linhas,
        "ignoradas": ignoradas,
    }


def _marcos(e: EntradaLineage, agora: datetime) -> _Marcos:
    def primeiro(status: str) -> datetime | None:
        ev = next((ev for ev in e.eventos if ev["tipo"] == "spec" and ev.get("status") == status), None)
        return datetime.fromisoformat(ev["em"]) if ev else None

    encerrada, fim = fim_da_spec(e, agora)
    ultimo = fim if encerrada else None  # spec antiga, sem o evento: o último evento, só se ela já acabou
    entregue = primeiro("mergeada") or (ultimo if e.spec.pr.status == "mergeado" else None)
    abertos, fechados = _ciclos_do_pr(e.eventos)
    if not fechados and e.spec.pr.status == "fechado" and ultimo is not None:
        fechados = [ultimo]  # spec antiga, sem o evento de arquivamento
    return _Marcos(entregue, tuple(abertos), tuple(fechados))


def _ciclos_do_pr(eventos: Sequence[dict[str, Any]]) -> tuple[list[datetime], list[datetime]]:
    """Aberturas e fechamentos sem merge, pelos eventos `spec`. Voltar a `pr_aberto` depois de pedir mudanças, com o
    mesmo PR aberto, não é abertura nova; arquivar sem ter mergeado é fechar sem merge."""
    abertos: list[datetime] = []
    fechados: list[datetime] = []
    aberto: str | None = None  # URL do PR aberto agora ("" se o evento não traz a URL)
    mergeado = False
    for ev in eventos:
        if ev["tipo"] != "spec":
            continue
        status, em = ev.get("status"), datetime.fromisoformat(ev["em"])
        if status == "pr_aberto" and (aberto is None or (ev.get("pr") or "") != aberto):
            abertos.append(em)
            aberto, mergeado = ev.get("pr") or "", False
        elif status == "mergeada":
            mergeado = True
        elif status == "arquivada" and aberto is not None:
            if not mergeado:
                fechados.append(em)
            aberto = None
    return abertos, fechados


def _linha(e: EntradaLineage, n: dict[str, Any], entregue_em: datetime) -> dict[str, Any]:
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


def _semanas(abertos: Sequence[datetime], mergeados: Sequence[datetime], periodo: Periodo) -> dict[str, Any]:
    """PRs abertos e mergeados por semana (segunda a domingo), até as últimas `MAX_SEMANAS`. As datas vão para o
    fuso do fim do período antes de virar semana: eventos gravados em outro fuso caem na semana certa."""
    fuso = periodo.ate.tzinfo

    def semana(d: datetime) -> date:
        dia = d.astimezone(fuso).date()
        return dia - timedelta(days=dia.weekday())

    datas = [*abertos, *mergeados]
    if periodo.desde is None and not datas:
        return {"semanas": [], "semanas_omitidas": 0}
    inicio, fim = semana(periodo.desde or min(datas)), semana(periodo.ate)
    todas = [inicio + timedelta(days=7 * i) for i in range((fim - inicio).days // 7 + 1)]
    por_a, por_m = Counter(map(semana, abertos)), Counter(map(semana, mergeados))
    return {
        "semanas": [
            {"inicio": s.isoformat(), "abertos": por_a[s], "mergeados": por_m[s]} for s in todas[-MAX_SEMANAS:]
        ],
        "semanas_omitidas": max(0, len(todas) - MAX_SEMANAS),
    }


def _etapas(tempos: Sequence[dict[str, float]]) -> list[dict[str, Any]]:
    """Média por spec entregue do tempo em cada etapa. O intervalo demanda → merge é fatiado pelos eventos `spec`:
    o tempo entre um status e o próximo vai para a etapa do status; a soma é a duração da spec."""
    if not tempos:
        return []
    soma = dict.fromkeys((nome for nome, _ in ETAPAS), 0.0)
    for tempo in tempos:
        for nome, segundos in tempo.items():
            soma[nome] += segundos
    total = sum(soma.values())
    medias = [
        {"nome": nome, "media_s": round(s / len(tempos)), "fracao": round(s / total, 4) if total else 0.0}
        for nome, s in soma.items()
    ]
    return sorted(medias, key=lambda x: x["media_s"], reverse=True)


def tempo_por_etapa(e: EntradaLineage, fim: datetime) -> dict[str, float]:
    """Segundos em cada etapa, da criação da spec até `fim`. Antes do primeiro evento, a spec está nas tarefas.
    Tempo num status fora de `ETAPAS` (ex.: arquivada e depois reaberta) não conta."""
    etapa_do = ETAPA_DO_STATUS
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
                _celula(s["id"]),
                _celula(s["titulo"]),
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


def _celula(texto: str) -> str:
    """Planilha executa célula que começa com = + - @ como fórmula: um apóstrofo na frente a deixa como texto."""
    return "'" + texto if texto[:1] in ("=", "+", "-", "@", "\t", "\r") else texto


def _markdown_seguro(texto: str) -> str:
    """Título numa linha só e sem marcação ativa (link, imagem, ênfase, célula de tabela)."""
    return re.sub(r"([\\`*_\[\]()<>!|#~])", r"\\\1", " ".join(texto.split()))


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
    if d.get("anterior"):
        linhas += ["", _linha_do_anterior(d["anterior"])]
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
            titulo_seguro = _markdown_seguro(s["titulo"])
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
    if url.startswith(("http://", "https://")) and not re.search(r"[\s()<>]", url):
        return f"[{rotulo}](<{url}>)"
    return rotulo if pr["numero"] else "—"


def _linha_do_anterior(a: dict[str, Any]) -> str:
    n, rev = a["numeros"], a["numeros"]["primeira_revisao"]
    datas = f"{datetime.fromisoformat(a['desde']):%d/%m/%Y} a {datetime.fromisoformat(a['ate']):%d/%m/%Y}"
    partes = [
        f"{n['entregues']} spec(s) entregue(s)",
        f"{n['prs']['abertos']} PR(s) aberto(s)",
        f"{n['prs']['mergeados']} mergeado(s)",
        f"1ª revisão {round(rev['fracao'] * 100)}%" if rev["com_revisao"] else "sem revisão",
        f"mediana {duracao(n['mediana_s'])}" if n["mediana_s"] is not None else "sem mediana",
        f"custo {_usd(n['custo_usd'])}",
    ]
    return f"Período anterior ({datas}): " + ", ".join(partes) + "."


def _rotulo_do_periodo(d: dict[str, Any]) -> str:
    p = d["periodo"]
    ate = datetime.fromisoformat(p["ate"])
    if p["desde"] is None:
        return f"tudo, até {ate:%d/%m/%Y}"
    datas = f"{datetime.fromisoformat(p['desde']):%d/%m/%Y} a {ate:%d/%m/%Y}"
    return f"{p['rotulo']} ({datas})" if p["rotulo"] else datas


def duracao(segundos: float) -> str:
    minutos = round(segundos / 60)
    horas = minutos // 60
    if horas >= 24:
        return f"{horas // 24} d {horas % 24} h"
    return f"{horas} h {minutos % 60:02d}" if horas else f"{minutos} min"
