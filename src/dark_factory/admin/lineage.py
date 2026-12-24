"""Lineage da spec: tudo o que aconteceu nela, da demanda ao merge — números, etapas, tarefas com suas marcas e
commits (os da integração e os substituídos, com o motivo).

`montar_lineage` é pura (recebe tudo, inclusive `agora`); `ler_lineage` lê os arquivos da fábrica e a chama.
Os commits vêm dos eventos `commit` da linha do tempo, gravados enquanto o git existia: depois do merge, worktrees
e branches da spec são apagados.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dark_factory.domain.models import Spec, StatusSpec, StatusTarefa, Tarefa
from dark_factory.host_svc.base import url_do_commit
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo, descrever, spans_da_spec

SINCRONIZACAO = "sincronizacao"
AVISO_ANTIGA = "commits não registrados para specs anteriores à 0.6.0"
MARCAS_DE_TAREFA = frozenset({"criada", "iniciada", "devolvida", "bloqueada"})


@dataclass(frozen=True, slots=True)
class EntradaLineage:
    spec: Spec
    tarefas: Sequence[Tarefa]
    eventos: Sequence[dict[str, Any]]
    """Eventos da linha do tempo da spec, em ordem de tempo."""
    spans: Sequence[dict[str, Any]]
    """Spans de custo da spec (com `tarefa` quando o turno era de uma tarefa)."""
    nomes: Mapping[str, str]


def montar_lineage(e: EntradaLineage, agora: datetime) -> dict[str, Any]:
    commits, merge_sha = _commits(e)
    encerrada, fim = fim_da_spec(e, agora)
    return {
        "spec": {
            "id": e.spec.id,
            "titulo": e.spec.titulo,
            "status": e.spec.status.value,
            "criada_em": e.spec.criada_em.isoformat(),
            "pr": e.spec.pr.url,
            "issue": e.spec.issue,
        },
        "gerado_em": agora.isoformat(),
        "inicio": e.spec.criada_em.isoformat(),
        "fim": fim.isoformat(),
        "encerrada": encerrada,
        "numeros": _numeros(e, commits, _duracao(e, fim)),
        "rastro": _rastro(e, commits, merge_sha),
        "etapas": _etapas(e, merge_sha),
        "tarefas": _tarefas(e),
        "commits": commits,
        "merge_sha": merge_sha,
        "aviso": _aviso(e),
    }


def ler_lineage(store: FactoryStore, spec_id: str, agora: datetime) -> dict[str, Any]:
    """Lê spec, tarefas, linha do tempo e traces. `NaoEncontrado` se a spec não existe."""
    spec = store.obter_spec(spec_id)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    return montar_lineage(entrada_da_spec(store, spec, spans_da_spec(store.runtime, spec.id), nomes), agora)


def entrada_da_spec(
    store: FactoryStore, spec: Spec, spans: Sequence[dict[str, Any]], nomes: Mapping[str, str]
) -> EntradaLineage:
    """Tarefas e linha do tempo (em ordem de tempo) da spec, com os spans e os nomes que o chamador já leu."""
    eventos = sorted(LinhaDoTempo(store.runtime).da_spec(spec.id), key=lambda ev: datetime.fromisoformat(ev["em"]))
    return EntradaLineage(spec, store.listar_tarefas(spec.id), eventos, spans, nomes)


# ---------- commits ----------


def _commits(e: EntradaLineage) -> tuple[list[dict[str, Any]], str | None]:
    """Cada sha visto, uma vez, com a situação: `vigente` (no último retrato da integração), `pendente` (tentativa
    ainda em revisão) ou `substituido`, com o motivo (tentativa devolvida, nova tentativa ou reescrito na
    sincronização)."""
    vistos: dict[str, dict[str, Any]] = {}
    vigentes: set[str] = set()
    ultima_tentativa: dict[str, str] = {}
    motivos: dict[str, str] = {}
    absorvidas: set[str] = set()
    """Tentativas que viraram o squash: já aparecem como marca na tarefa; na lista, só poluiriam."""
    merge_sha: str | None = None
    for ev in e.eventos:
        if ev["tipo"] == "tarefa" and ev.get("acao") == "devolvida" and ev.get("tarefa") in ultima_tentativa:
            motivos[ultima_tentativa.pop(ev["tarefa"])] = "tentativa devolvida"
            continue
        if ev["tipo"] != "commit":
            continue
        lista = ev.get("commits", [])
        for c in lista:
            vistos.setdefault(c["sha"], {**c, "tarefa": c.get("tarefa") or ev.get("tarefa"), "em": ev["em"]})
        acao = ev.get("acao")
        if acao == "tentativa":
            for c in lista:
                tarefa = ev.get("tarefa") or c.get("tarefa")
                anterior = ultima_tentativa.get(tarefa)
                if anterior and anterior != c["sha"]:
                    motivos[anterior] = "nova tentativa"  # reportou de novo sem ter sido devolvida
                ultima_tentativa[tarefa] = c["sha"]
        elif acao == "integrado":
            if (tentativa := ultima_tentativa.pop(str(ev.get("tarefa")), None)) is not None:
                absorvidas.add(tentativa)
            vigentes |= {c["sha"] for c in lista}
        elif acao in ("sincronizado", "mergeado"):
            novos = {c["sha"] for c in lista}
            for sha in vigentes - novos:
                motivos[sha] = "reescrito na sincronização"
            vigentes = novos
            merge_sha = ev.get("merge_sha") or merge_sha
    pendentes = set(ultima_tentativa.values())
    visiveis = (c for sha, c in vistos.items() if sha not in absorvidas or sha in vigentes)
    return [_commit(c, vigentes, pendentes, motivos, e.spec.pr.url) for c in visiveis], merge_sha


def _commit(
    c: dict[str, Any], vigentes: set[str], pendentes: set[str], motivos: Mapping[str, str], pr: str | None
) -> dict[str, Any]:
    sha = c["sha"]
    situacao = "vigente" if sha in vigentes else "pendente" if sha in pendentes else "substituido"
    return {
        "sha": sha,
        "curto": sha[:7],
        "tarefa": c.get("tarefa"),
        "mensagem": c.get("mensagem", ""),
        "autor": c.get("autor", ""),
        "adicionadas": int(c.get("adicionadas", 0)),
        "removidas": int(c.get("removidas", 0)),
        "arquivos": list(c.get("arquivos", [])),
        "em": c["em"],
        "situacao": situacao,
        "motivo": motivos.get(sha) if situacao == "substituido" else None,
        "url": url_do_commit(pr, sha) if situacao == "vigente" else None,
    }


# ---------- números ----------


def _numeros(e: EntradaLineage, commits: Sequence[dict[str, Any]], duracao_s: float) -> dict[str, Any]:
    vigentes = [c for c in commits if c["situacao"] == "vigente"]
    devolvidas = [ev["tarefa"] for ev in e.eventos if ev["tipo"] == "tarefa" and ev.get("acao") == "devolvida"]
    gates = [ev for ev in e.eventos if ev["tipo"] == "gate"]
    revisoes = [ev for ev in e.eventos if ev["tipo"] == "revisao"]
    qa = Counter(ev.get("decisao") for ev in e.eventos if ev["tipo"] == "qa")
    return {
        "tarefas": {
            "trabalho": sum(1 for t in e.tarefas if not t.sistema),
            "sistema": sum(1 for t in e.tarefas if t.sistema),
        },
        "commits": {
            "vigentes": len(vigentes),
            "substituidos": sum(1 for c in commits if c["situacao"] == "substituido"),
            "adicionadas": sum(c["adicionadas"] for c in vigentes),
            "removidas": sum(c["removidas"] for c in vigentes),
        },
        "devolucoes": {"total": len(devolvidas), "tarefas": sorted(set(devolvidas))},
        "gates": {
            "ok": sum(1 for g in gates if g.get("ok")),
            "falhou": sum(1 for g in gates if not g.get("ok")),
            "abortado": sum(1 for ev in e.eventos if ev["tipo"] == "gate_abortado"),
        },
        "revisoes": {
            "total": len(revisoes),
            "pedidos_de_mudanca": sum(1 for r in revisoes if r.get("decisao") != "aprovar"),
        },
        "qa": {"aprovar": qa["aprovar"], "reprovar": qa["reprovar"]},
        "duracao_s": round(duracao_s),
        "custo": _custo(e.spans),
    }


def _custo(spans: Sequence[dict[str, Any]]) -> dict[str, Any]:
    total = sum(float(s.get("custo_usd", 0.0)) for s in spans)
    com_tarefa = custo_por_tarefa(spans)
    maior = max(com_tarefa.items(), key=lambda kv: kv[1], default=None)
    return {
        "total_usd": round(total, 6),
        "sem_tarefa_usd": round(total - sum(com_tarefa.values()), 6),
        "maior": {"tarefa": maior[0], "usd": round(maior[1], 6), "fracao": maior[1] / total if total else 0.0}
        if maior and maior[1] > 0
        else None,
    }


def custo_por_tarefa(spans: Sequence[dict[str, Any]]) -> dict[str, float]:
    soma: defaultdict[str, float] = defaultdict(float)
    for s in spans:
        if s.get("tarefa"):
            soma[s["tarefa"]] += float(s.get("custo_usd", 0.0))
    return dict(soma)


def numeros_da_spec(e: EntradaLineage, agora: datetime) -> dict[str, Any]:
    """Só os números do lineage (os mesmos de `montar_lineage`), sem marcas, etapas nem textos: para agregar
    muitas specs, como no relatório."""
    commits, _ = _commits(e)
    _, fim = fim_da_spec(e, agora)
    return _numeros(e, commits, _duracao(e, fim))


def _duracao(e: EntradaLineage, fim: datetime) -> float:
    """Da demanda até `fim`; nunca negativa (spec com `criada_em` depois do primeiro evento)."""
    return max(0.0, (fim - e.spec.criada_em).total_seconds())


def fim_da_spec(e: EntradaLineage, agora: datetime) -> tuple[bool, datetime]:
    """Até o merge (evento `spec` mergeada) ou até agora. Spec fechada sem o evento: até o último evento."""
    merge = next((ev for ev in e.eventos if ev["tipo"] == "spec" and ev.get("status") == "mergeada"), None)
    if merge:
        return True, datetime.fromisoformat(merge["em"])
    if e.spec.status in (StatusSpec.MERGEADA, StatusSpec.ARQUIVADA):
        return True, datetime.fromisoformat(e.eventos[-1]["em"]) if e.eventos else e.spec.criada_em
    return False, agora


def _aviso(e: EntradaLineage) -> str | None:
    feitas = any(t.status is StatusTarefa.DONE and not t.sistema for t in e.tarefas)
    registrou = any(ev["tipo"] == "commit" for ev in e.eventos)
    return AVISO_ANTIGA if feitas and not registrou else None


# ---------- etapas ("Caminho da spec") ----------


def _etapas(e: EntradaLineage, merge_sha: str | None) -> list[dict[str, Any]]:
    evs = e.eventos
    etapas: list[dict[str, Any]] = [_etapa("Demanda", e.spec.criada_em.isoformat(), None, _issue(e.spec.issue))]
    tarefas = [ev for ev in evs if ev["tipo"] == "tarefa"]
    if tarefas:
        trabalho = [t for t in e.tarefas if not t.sistema]
        pessoas = {t.responsavel for t in trabalho if t.responsavel}
        etapas.append(
            _etapa(
                "Tarefas",
                tarefas[0]["em"],
                tarefas[-1]["em"],
                f"{len(trabalho)} tarefa(s), {len(pessoas)} persona(s)",
            )
        )
    conflito = any(t.sistema == SINCRONIZACAO for t in e.tarefas)
    sinc = [ev for ev in evs if ev["tipo"] == "commit" and ev.get("acao") == "sincronizado"]
    quando = sinc[0]["em"] if sinc else (tarefas[-1]["em"] if tarefas else None)
    if quando and (sinc or conflito):
        nota = "conflito resolvido" if conflito else "rebase automático"
        etapas.append(_etapa("Sincronização", quando, sinc[-1]["em"] if len(sinc) > 1 else None, nota, conflito))
    qa = [ev for ev in evs if ev["tipo"] == "qa"]
    if qa:
        reprovou = sum(1 for ev in qa if ev.get("decisao") == "reprovar")
        nota = f"reprovada {reprovou}x, depois {qa[-1]['decisao']}" if reprovou else "aprovada"
        etapas.append(_etapa("QA", qa[0]["em"], qa[-1]["em"] if len(qa) > 1 else None, nota, bool(reprovou)))
    pr = next((ev for ev in evs if ev["tipo"] == "spec" and ev.get("status") == "pr_aberto"), None)
    if pr:
        etapas.append(_etapa(_nome_do_pr(pr.get("pr") or e.spec.pr.url), pr["em"], None, "aberto"))
    revisoes = [ev for ev in evs if ev["tipo"] == "revisao"]
    if revisoes:
        pedidos = sum(1 for ev in revisoes if ev.get("decisao") != "aprovar")
        nota = f"{pedidos} pedido(s) de mudança" if pedidos else "aprovado"
        fim = revisoes[-1]["em"] if len(revisoes) > 1 else None
        etapas.append(_etapa("Revisão", revisoes[0]["em"], fim, nota, bool(pedidos)))
    dono = [ev for ev in evs if ev["tipo"] == "aprovacao"]
    if dono:
        aprovou = dono[-1].get("decisao") == "aprovar"
        etapas.append(_etapa("Dono", dono[-1]["em"], None, "aprovou" if aprovou else "reprovou", not aprovou))
    merge = next((ev for ev in evs if ev["tipo"] == "spec" and ev.get("status") == "mergeada"), None)
    if merge:
        etapas.append(_etapa("Merge", merge["em"], None, merge_sha[:7] if merge_sha else ""))
    return sorted(etapas, key=lambda et: datetime.fromisoformat(et["inicio"]))


def _etapa(nome: str, inicio: str, fim: str | None, nota: str | None, alerta: bool = False) -> dict[str, Any]:
    return {"nome": nome, "inicio": inicio, "fim": fim, "nota": nota or "", "alerta": alerta}


def _issue(issue: str | None) -> str:
    return f"issue #{issue}" if issue and issue.isdigit() else (f"issue {issue}" if issue else "")


def numero_do_pr(url: str | None) -> str | None:
    """O número no fim da URL do PR (GitHub, Azure DevOps e host local); None se não houver."""
    numero = (url or "").rstrip("/").rsplit("/", 1)[-1]
    return numero if numero.isdigit() else None


def _nome_do_pr(url: str | None) -> str:
    numero = numero_do_pr(url)
    return f"PR #{numero}" if numero else "PR"


# ---------- tarefas ao longo do tempo ----------


def _rastro(e: EntradaLineage, commits: Sequence[dict[str, Any]], merge_sha: str | None) -> dict[str, Any]:
    """A visão macro: a spec virou estas tarefas, cada uma implementada neste(s) commit(s), dentro deste PR.
    Só os commits vigentes (e os em revisão); os substituídos ficam no histórico. Tarefa de sistema sem commit
    (sincronização, por exemplo) fica de fora."""
    por_tarefa: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in commits:
        if c["situacao"] != "substituido" and c["tarefa"]:
            por_tarefa[c["tarefa"]].append({k: c[k] for k in ("sha", "curto", "url", "situacao")})
    devolucoes = Counter(
        ev.get("tarefa") for ev in e.eventos if ev["tipo"] == "tarefa" and ev.get("acao") == "devolvida"
    )
    return {
        "pr": {"url": e.spec.pr.url, "numero": numero_do_pr(e.spec.pr.url), "status": e.spec.pr.status},
        "merge_sha": merge_sha,
        "tarefas": [
            {
                "id": t.id,
                "titulo": t.titulo,
                "sistema": t.sistema,
                "status": t.status.value,
                "devolucoes": devolucoes[t.id],
                "commits": por_tarefa.get(t.id, []),
            }
            for t in e.tarefas
            if not t.sistema or por_tarefa.get(t.id)
        ],
    }


def _tarefas(e: EntradaLineage) -> list[dict[str, Any]]:
    custos = custo_por_tarefa(e.spans)
    por_tarefa: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in e.eventos:
        if (marca := _marca(ev, e.nomes)) is not None:
            por_tarefa[ev["tarefa"]].append(marca)
    linhas = []
    for t in e.tarefas:
        marcas = por_tarefa.get(t.id, [])
        commits = sum(1 for m in marcas if m["tipo"] == "commit")
        devolucoes = sum(1 for m in marcas if m["tipo"] == "devolvida")
        resumo = f"{commits} commit(s)" + (f" · devolvida {devolucoes}x" if devolucoes else "")
        linhas.append(
            {
                "id": t.id,
                "titulo": t.titulo,
                "responsavel": e.nomes.get(t.responsavel or "", None),
                "sistema": t.sistema,
                "status": t.status.value,
                "custo_usd": round(custos.get(t.id, 0.0), 6),
                "inicio": marcas[0]["em"] if marcas else None,
                "fim": marcas[-1]["em"] if marcas else None,
                "resumo": resumo,
                "marcas": marcas,
            }
        )
    return linhas


def _marca(ev: dict[str, Any], nomes: Mapping[str, str]) -> dict[str, Any] | None:
    if not ev.get("tarefa"):
        return None
    tipo = ev["tipo"]
    if tipo == "tarefa":
        nome = ev.get("acao") if ev.get("acao") in MARCAS_DE_TAREFA else None
    elif tipo == "commit" and ev.get("acao") in ("tentativa", "integrado"):
        nome = "tentativa" if ev["acao"] == "tentativa" else "commit"
    elif tipo == "gate":
        nome = "gate_ok" if ev.get("ok") else "gate_falhou"
    elif tipo == "gate_abortado":
        nome = "gate_abortado"
    elif tipo == "travamento":
        nome = "travada"
    else:
        nome = None
    if nome is None:
        return None
    shas = [c["sha"] for c in ev.get("commits", [])]
    return {"em": ev["em"], "tipo": nome, "texto": descrever(ev, dict(nomes)), "sha": shas[0] if shas else None}


# ---------- texto (CLI e MCP) ----------


def texto_do_lineage(d: Mapping[str, Any]) -> str:
    s, n = d["spec"], d["numeros"]
    horas, resto = divmod(n["duracao_s"] // 60, 60)
    duracao = f"{horas} h {resto:02d}" if horas else f"{resto} min"
    custo = n["custo"]
    maior = f" ({custo['maior']['fracao']:.0%} em {custo['maior']['tarefa']})" if custo["maior"] else ""
    linhas = [
        f"{s['id']} · {s['titulo']} · {s['status']}",
        f"Tarefas: {n['tarefas']['trabalho']} de trabalho, {n['tarefas']['sistema']} de sistema",
        f"Commits: {n['commits']['vigentes']} (+{n['commits']['adicionadas']} -{n['commits']['removidas']}), "
        f"{n['commits']['substituidos']} substituído(s)",
        f"Devoluções: {n['devolucoes']['total']}"
        + (f" ({', '.join(n['devolucoes']['tarefas'])})" if n["devolucoes"]["tarefas"] else ""),
        f"Gates: {n['gates']['ok']} ok, {n['gates']['falhou']} falhou"
        + (f", {n['gates']['abortado']} interrompido(s)" if n["gates"]["abortado"] else ""),
        f"Revisões do PR: {n['revisoes']['total']} ({n['revisoes']['pedidos_de_mudanca']} pedido(s) de mudança)",
        f"Duração: {duracao}{'' if d['encerrada'] else ' (em andamento)'}",
        f"Custo: US$ {custo['total_usd']:.2f}{maior}",
    ]
    if d["aviso"]:
        linhas.append(f"Aviso: {d['aviso']}")
    linhas += ["", *_texto_do_rastro(d)]
    linhas.append(
        "\nCaminho: " + " → ".join(f"{et['nome']}" + (f" ({et['nota']})" if et["nota"] else "") for et in d["etapas"])
    )
    linhas.append("\nTarefas:")
    for t in d["tarefas"]:
        quem = t["responsavel"] or "sem responsável"
        linhas.append(f"  {t['id']} {t['titulo']} · {quem} · {t['resumo']} · US$ {t['custo_usd']:.2f}")
    linhas.append("\nTodos os commits:")
    for c in d["commits"]:
        situacao = {"vigente": "", "pendente": " [em revisão]"}.get(c["situacao"], f" [substituído: {c['motivo']}]")
        linhas.append(
            f"  {c['curto']} {c['tarefa'] or '—'} {c['mensagem']} (+{c['adicionadas']} -{c['removidas']}){situacao}"
        )
    return "\n".join(linhas)


def _texto_do_rastro(d: Mapping[str, Any]) -> list[str]:
    r, s = d["rastro"], d["spec"]
    pr = r["pr"]
    situacao = {"aberto": "aberto", "mergeado": "mergeado", "fechado": "fechado sem merge"}.get(pr["status"] or "", "")
    if pr["url"]:
        nome = f"PR #{pr['numero']}" if pr["numero"] else "PR"
        cabeca = f"{nome}{f' · {situacao}' if situacao else ''}" + (
            f" (merge {r['merge_sha'][:7]})" if r["merge_sha"] else ""
        )
    else:
        cabeca = "PR ainda não aberto"
    linhas = ["Rastro:", f"{s['id']} · {s['titulo']}", f"└─ {cabeca}"]
    for i, t in enumerate(r["tarefas"]):
        ramo = "└─" if i == len(r["tarefas"]) - 1 else "├─"
        shas = ", ".join(c["curto"] + (" (em revisão)" if c["situacao"] == "pendente" else "") for c in t["commits"])
        dev = f" ({t['devolucoes']} devolução(ões))" if t["devolucoes"] else ""
        linhas.append(f"   {ramo} {t['id']} {t['titulo']} · {shas or 'sem commit'}{dev}")
    return linhas
