"""Linha do tempo de cada spec: os eventos do fluxo com `spec`, gravados em `.runtime/linhas/<SPEC>.jsonl`."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.git_svc.integration import CommitInfo
from dark_factory.orchestrator.events import EventBus, Evento
from dark_factory.store import jsonl_io

TIPOS_DO_FLUXO = frozenset(
    {"spec", "tarefa", "gate", "gate_abortado", "commit", "revisao", "qa", "aprovacao", "orcamento", "travamento"}
)
"""O que entra na linha do tempo. Mensagens, traces e status de persona ficam de fora: são ruído aqui."""


class LinhaDoTempo:
    def __init__(self, runtime: Path) -> None:
        self.pasta = runtime / "linhas"

    def gravar(self, evento: Evento) -> None:
        spec = evento.dados.get("spec")
        if evento.tipo not in TIPOS_DO_FLUXO or not spec:
            return
        jsonl_io.acrescentar(
            self.pasta / f"{str(spec).upper()}.jsonl",
            {"tipo": evento.tipo, "em": evento.em.isoformat(), **evento.dados},
        )

    def da_spec(self, spec_id: str) -> list[dict[str, Any]]:
        return list(jsonl_io.ler(self.pasta / f"{spec_id.upper()}.jsonl"))

    def todas(self) -> Iterator[dict[str, Any]]:
        for arq in sorted(self.pasta.glob("*.jsonl")) if self.pasta.exists() else []:
            yield from jsonl_io.ler(arq)


def publicar_commits(eventos: EventBus, spec_id: str, acao: str, commits: list[CommitInfo], **extras: object) -> None:
    """Evento `commit` da linha do tempo. `acao`: tentativa (o executor reportou), integrado (squash na integração),
    sincronizado (rebase na base, retrato de todos) ou mergeado (retrato final, com `merge_sha`). O lineage guarda
    o git assim porque, depois do merge, worktrees e branches da spec são apagados."""
    eventos.publicar("commit", spec=spec_id, acao=acao, commits=[c.como_dict() for c in commits], **extras)


def descrever(ev: dict[str, Any], nomes: dict[str, str]) -> str:
    quem = nomes.get(ev.get("responsavel") or ev.get("persona") or "", "")
    tipo, acao = ev["tipo"], ev.get("acao")
    if tipo == "spec":
        pr = f" ({ev['pr']})" if ev.get("pr") and ev.get("status") in ("pr_aberto", "mergeada") else ""
        return f"spec → {ev['status']}{pr}"
    if tipo == "tarefa":
        detalhe = f": {ev['motivo']}" if ev.get("motivo") else ""
        por = f" por {nomes.get(ev['por'], ev['por'])}" if ev.get("por") and acao == "devolvida" else ""
        return f"{ev['tarefa']} {acao or ev.get('status', '')}{por}{detalhe}" + (f" · {quem}" if quem else "")
    if tipo == "gate":
        alvo = f" {ev['tarefa']}" if ev.get("tarefa") else ""
        return f"gate {ev['rotulo']}{alvo}: {'ok' if ev['ok'] else 'FALHOU'} ({ev.get('duracao_s', 0)} s)"
    if tipo == "revisao":
        return f"revisão do PR: {ev['decisao']} · {nomes.get(ev['revisor'], '')}"
    if tipo == "qa":
        motivos = f": {'; '.join(ev['motivos'])}" if ev.get("motivos") else ""
        return f"QA: {ev['decisao']}{motivos}"
    if tipo == "commit":
        shas = ", ".join(str(c["sha"])[:8] for c in ev.get("commits", []))
        alvo = f" {ev['tarefa']}" if ev.get("tarefa") else ""
        return f"commit {acao}{alvo}: {shas or '—'}"
    if tipo == "gate_abortado":
        return f"gate {ev['rotulo']} interrompido: {ev.get('erro', '')}"
    if tipo == "travamento":
        return f"{quem or 'persona'} travou em {ev['tarefa']}: {ev['motivo']}"
    return f"{tipo} {acao or ''}".strip()


def spans_por_spec(runtime: Path) -> dict[str, list[dict[str, Any]]]:
    """Todos os spans de custo com spec, agrupados por spec (id em maiúsculas), cada grupo em ordem de tempo.
    Para quem precisa de várias specs: lê os traces uma vez só."""
    pasta = runtime / "traces"
    grupos: dict[str, list[dict[str, Any]]] = {}
    for arq in sorted(pasta.glob("*.jsonl")) if pasta.exists() else []:
        for s in jsonl_io.ler(arq):
            if s.get("spec"):
                grupos.setdefault(str(s["spec"]).upper(), []).append(s)
    return {k: sorted(v, key=lambda s: s["em"]) for k, v in grupos.items()}


def ultimo_turno_por_persona(runtime: Path) -> dict[str, datetime]:
    """Quando cada persona terminou o último turno (o span é gravado no fim): a última atividade registrada."""
    pasta = runtime / "traces"
    ultimo: dict[str, datetime] = {}
    for arq in sorted(pasta.glob("*.jsonl")) if pasta.exists() else []:
        for s in jsonl_io.ler(arq):
            if s.get("persona") and s.get("em"):
                em = datetime.fromisoformat(s["em"])
                if s["persona"] not in ultimo or em > ultimo[s["persona"]]:
                    ultimo[s["persona"]] = em
    return ultimo


def spans_da_spec(runtime: Path, spec_id: str) -> list[dict[str, Any]]:
    """Os spans de custo (traces) com esta spec, em ordem de tempo."""
    pasta = runtime / "traces"
    return sorted(
        (
            s
            for arq in (sorted(pasta.glob("*.jsonl")) if pasta.exists() else [])
            for s in jsonl_io.ler(arq)
            if str(s.get("spec", "")).upper() == spec_id.upper()
        ),
        key=lambda s: s["em"],
    )


def linha_com_custo(runtime: Path, spec_id: str) -> list[dict[str, Any]]:
    """Os eventos da spec em ordem, cada um com o custo acumulado da spec até ali (dos spans com `spec`)."""
    eventos = sorted(LinhaDoTempo(runtime).da_spec(spec_id), key=lambda e: e["em"])
    spans = spans_da_spec(runtime, spec_id)
    total, i = 0.0, 0
    for ev in eventos:
        while i < len(spans) and spans[i]["em"] <= ev["em"]:
            total += float(spans[i].get("custo_usd", 0.0))
            i += 1
        ev["custo_acumulado_usd"] = round(total, 6)
    return eventos


def marcos_da_spec(runtime: Path, spec_id: str, nomes: dict[str, str]) -> list[str]:
    """O que fugiu do caminho feliz (devoluções, gates que falharam, QA, revisões, travamentos) e o custo total:
    o resumo de "como foi" que vai para a nota de histórico do cérebro."""
    eventos = linha_com_custo(runtime, spec_id)
    marcos = [
        descrever(ev, nomes)
        for ev in eventos
        if (ev["tipo"] == "tarefa" and ev.get("acao") in ("devolvida", "bloqueada"))
        or (ev["tipo"] == "gate" and not ev.get("ok"))
        or ev["tipo"] in ("qa", "revisao", "travamento")
    ]
    if eventos:
        marcos.append(f"custo da spec até o merge: US$ {eventos[-1]['custo_acumulado_usd']:.4f}")
    return marcos


def texto_da_linha(runtime: Path, spec_id: str, nomes: dict[str, str]) -> str:
    eventos = linha_com_custo(runtime, spec_id)
    if not eventos:
        return "Linha do tempo vazia (eventos são gravados a partir desta versão)."
    return "\n".join(
        f"{ev['em'][:16].replace('T', ' ')}  US$ {ev['custo_acumulado_usd']:.4f}  {descrever(ev, nomes)}"
        for ev in eventos
    )
