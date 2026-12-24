"""Panorama da fábrica em texto: o que está acontecendo agora, para o MCP de administração e a CLI."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from dark_factory.domain.models import Spec, StatusSpec, StatusTarefa
from dark_factory.orchestrator.ociosidade import tem_tarefa_aberta
from dark_factory.orchestrator.session_state import EstadoSessoes
from dark_factory.providers.isolamento import Nivel, nivel_efetivo
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.linha_do_tempo import texto_da_linha

ENCERRADAS = {StatusSpec.MERGEADA}


@dataclass(frozen=True, slots=True)
class AoVivo:
    """O que só o serve sabe. Fora do ar, o panorama sai só dos arquivos."""

    pausada: bool = False
    motivo: str | None = None
    custo_total_usd: float = 0.0
    personas: dict[str, dict[str, Any]] = field(default_factory=dict)


def panorama(store: FactoryStore, ao_vivo: AoVivo | None = None, todas_as_specs: bool = False) -> str:
    f = store.carregar_fabrica()
    linhas = [f"# {f.nome}", f"Repositório alvo: {f.repo_alvo} (base {f.branch_base})"]
    if ao_vivo is None:
        linhas.append("Situação: fora do ar (suba com `dark-factory serve`)")
    else:
        situacao = f"pausada ({ao_vivo.motivo})" if ao_vivo.pausada else "rodando"
        teto = f" de US$ {f.teto_gasto_usd:.2f} (teto)" if f.teto_gasto_usd else " · sem teto de gasto"
        linhas.append(f"Situação: {situacao} · gasto US$ {ao_vivo.custo_total_usd:.2f}{teto}")

    specs = store.listar_specs()
    fazendo: dict[str, str] = {}
    for s in specs:
        for t in store.listar_tarefas(s.id):
            if t.status is StatusTarefa.DOING and t.responsavel:
                fazendo[t.responsavel] = f"{s.id}/{t.id} {t.titulo}"

    travadas = EstadoSessoes(store.runtime).travadas()
    nivel = Nivel(store.carregar_fabrica_commitada().isolamento)
    linhas.append("\n## Equipe")
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    for p in store.listar_personas():
        if not p.ativo:
            continue
        estado = (ao_vivo.personas.get(p.uuid, {}) if ao_vivo else {}).get("status") or "ociosa"
        if estado == "ociosa" and not tem_tarefa_aberta(store, p.uuid):
            estado = "aguardando ordens"
        estado = estado.replace("_", " ")
        if p.uuid in travadas:
            estado = f"TRAVADA: {travadas[p.uuid] or 'sem resposta'}"
        chefe = f" · chefe {nomes.get(p.superior, '—')}" if p.superior else ""
        linhas.append(
            f"- {p.nome} ({p.funcao}{chefe}) · {p.provedor.value}/{p.modelo} · {estado}"
            f" · {fazendo.get(p.uuid, 'sem tarefa')} · isolamento {nivel_efetivo(nivel, p.provedor.value).value}"
        )

    visiveis = [s for s in specs if todas_as_specs or s.status not in ENCERRADAS]
    linhas.append("\n## Specs" + ("" if todas_as_specs else " em aberto"))
    if not visiveis:
        linhas.append("- nenhuma")
    for s in visiveis:
        linhas.append(_linha_spec(store, s))
    pendentes = store.demandas_pendentes()
    if pendentes:
        linhas.append(
            f"\n{len(pendentes)} demanda(s) esperando o Supervisor: " + ", ".join(d.titulo for d in pendentes)
        )
    return "\n".join(linhas)


def _linha_spec(store: FactoryStore, s: Spec) -> str:
    contagem = Counter(t.status.value for t in store.listar_tarefas(s.id))
    tarefas = " ".join(f"{st} {contagem[st]}" for st in ("todo", "doing", "block", "done") if contagem[st])
    pr = f" · PR {s.pr.status}" + (f" {s.pr.url}" if s.pr.url else "") if s.pr.status else ""
    orcamento = " · BLOQUEADA PELO TETO DE GASTO (dark-factory spec liberar)" if s.bloqueada_orcamento else ""
    return f"- {s.id} {s.titulo} · {s.status.value} · {tarefas or 'sem tarefas'}{pr}{orcamento}"


def detalhe_spec(store: FactoryStore, spec_id: str) -> str:
    s = store.obter_spec(spec_id)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    linhas = [_linha_spec(store, s).removeprefix("- "), ""]
    for t in store.listar_tarefas(s.id):
        extra = f" · bloqueio: {t.bloqueio}" if t.bloqueio else ""
        extra += " · aguardando revisão" if t.aguardando_revisao else ""
        extra += f" · commit {t.commit[:8]}" if t.commit else ""
        linhas.append(f"- {t.id} [{t.status.value}] {t.titulo} · {nomes.get(t.responsavel or '', '—')}{extra}")
    return "\n".join(linhas)


def linha_do_tempo(store: FactoryStore, spec_id: str) -> str:
    store.obter_spec(spec_id)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    return f"## Linha do tempo da {spec_id}\n" + texto_da_linha(store.runtime, spec_id, nomes)
