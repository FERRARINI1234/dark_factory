from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.domain.models import (
    MODOS_DE_APROVACAO,
    TIPOS_DE_DESTINO,
    CatalogoAgentes,
    Demanda,
    Destino,
    Fabrica,
    Gate,
    Mensagem,
    Persona,
    Provedor,
    PullRequest,
    Sandbox,
    Spec,
    StatusSpec,
    StatusTarefa,
    Tarefa,
    TipoMensagem,
)


def _data(valor: Any) -> datetime:
    return valor if isinstance(valor, datetime) else datetime.fromisoformat(str(valor))


def persona_para_meta(p: Persona) -> dict[str, Any]:
    return {
        "uuid": p.uuid,
        "nome": p.nome,
        "funcao": p.funcao,
        "superior": p.superior,
        "provedor": p.provedor.value,
        "modelo": p.modelo,
        "agente_base": p.agente_base,
        "skills": list(p.skills),
        "mcps": list(p.mcps),
        "janela_contexto_max": p.janela_contexto_max,
        "pode_criar_personas": p.pode_criar_personas,
        "max_subordinados": p.max_subordinados,
        "criado_por": p.criado_por,
        "ativo": p.ativo,
    }


def persona_de_meta(meta: dict[str, Any], quem_sou: str = "", personalidade: str = "") -> Persona:
    return Persona(
        uuid=str(meta["uuid"]),
        nome=meta["nome"],
        funcao=meta["funcao"],
        superior=meta.get("superior"),
        provedor=Provedor(meta["provedor"]),
        modelo=meta["modelo"],
        agente_base=meta["agente_base"],
        skills=tuple(meta.get("skills") or ()),
        mcps=tuple(meta.get("mcps") or ()),
        janela_contexto_max=int(meta.get("janela_contexto_max", 120_000)),
        pode_criar_personas=bool(meta.get("pode_criar_personas", False)),
        max_subordinados=int(meta.get("max_subordinados", 5)),
        criado_por=meta.get("criado_por"),
        ativo=bool(meta.get("ativo", True)),
        quem_sou=quem_sou,
        personalidade=personalidade,
    )


def fabrica_para_meta(f: Fabrica) -> dict[str, Any]:
    return {
        "nome": f.nome,
        "repo_alvo": f.repo_alvo,
        "branch_base": f.branch_base,
        "host": f.host,
        "supervisor": f.supervisor,
        "revisor_pr": f.revisor_pr,
        "aprovacao": f.aprovacao,
        "qa": f.qa,
        "comando_qa": f.comando_qa,
        "catalogos_agentes": [{"provedor": c.provedor.value, "caminho": c.caminho} for c in f.catalogos_agentes],
        "kbs_externas": list(f.kbs_externas),
        "compactacao_pct": f.compactacao_pct,
        "paralelismo_max": f.paralelismo_max,
        "teto_gasto_usd": f.teto_gasto_usd,
        "teto_por_spec_usd": f.teto_por_spec_usd,
        "precos_usd_por_mtok": f.precos_usd_por_mtok,
        "mcps_disponiveis": f.mcps_disponiveis,
        "skills_disponiveis": list(f.skills_disponiveis),
        "sandbox": {"negar": list(f.sandbox.negar), "leitura_negada": list(f.sandbox.leitura_negada)},
        "notificacoes": [{"tipo": d.tipo, "url_env": d.url_env, "eventos": list(d.eventos)} for d in f.notificacoes],
        "isolamento": f.isolamento,
        "timeout_turno_s": f.timeout_turno_s,
        "retries_provedor": list(f.retries_provedor),
        "limite_memoria_linhas": f.limite_memoria_linhas,
        "ociosidade_max_h": f.ociosidade_max_h,
        "gates": None
        if f.gates is None
        else {
            "comando": f.gates.comando,
            "timeout_s": f.gates.timeout_s,
            "integracao": f.gates.integracao,
            "merge": f.gates.merge,
            **({"ambiente": list(f.gates.ambiente)} if f.gates.ambiente else {}),
        },
    }


def _gate(bruto: Any) -> Gate | None:
    if not isinstance(bruto, dict) or not bruto.get("comando"):
        return None
    return Gate(
        comando=str(bruto["comando"]),
        timeout_s=int(bruto.get("timeout_s", 600)),
        integracao=bool(bruto.get("integracao", True)),
        merge=bool(bruto.get("merge", True)),
        ambiente=tuple(str(v) for v in bruto.get("ambiente") or ()),
    )


def _escolha(valor: Any, campo: str, opcoes: tuple[str, ...]) -> str:
    if valor not in opcoes:
        raise ValueError(f"{campo}: {valor!r} inválido (use {', '.join(opcoes)})")
    return str(valor)


def _destino(bruto: Any) -> Destino:
    if not isinstance(bruto, dict) or bruto.get("tipo") not in TIPOS_DE_DESTINO or not bruto.get("url_env"):
        raise ValueError(
            f"notificacoes: cada destino precisa de tipo ({', '.join(TIPOS_DE_DESTINO)}) e url_env; recebido {bruto!r}"
        )
    return Destino(bruto["tipo"], str(bruto["url_env"]), tuple(bruto.get("eventos") or ()))


def _sandbox(bruto: Any) -> Sandbox:
    if not isinstance(bruto, dict):
        return Sandbox()
    negar = (
        tuple(str(c).strip() for c in bruto["negar"] or () if str(c).strip()) if "negar" in bruto else Sandbox().negar
    )
    leitura = tuple(str(c).strip() for c in bruto.get("leitura_negada") or () if str(c).strip())
    return Sandbox(negar=negar, leitura_negada=leitura)


def fabrica_de_meta(raiz: Path, meta: dict[str, Any], descricao: str = "") -> Fabrica:
    return Fabrica(
        raiz=raiz,
        nome=meta["nome"],
        repo_alvo=meta["repo_alvo"],
        branch_base=meta.get("branch_base", "main"),
        host=meta.get("host", "auto"),
        supervisor=meta.get("supervisor"),
        revisor_pr=meta.get("revisor_pr"),
        aprovacao=_escolha(meta.get("aprovacao", "automatica"), "aprovacao", MODOS_DE_APROVACAO),
        qa=meta.get("qa"),
        comando_qa=meta.get("comando_qa"),
        catalogos_agentes=tuple(
            CatalogoAgentes(Provedor(c["provedor"]), c["caminho"]) for c in meta.get("catalogos_agentes") or ()
        ),
        kbs_externas=tuple(meta.get("kbs_externas") or ()),
        compactacao_pct=int(meta.get("compactacao_pct", 80)),
        paralelismo_max=int(meta.get("paralelismo_max", 6)),
        teto_gasto_usd=meta.get("teto_gasto_usd"),
        teto_por_spec_usd=_opcional_float(meta.get("teto_por_spec_usd")),
        precos_usd_por_mtok=dict(meta.get("precos_usd_por_mtok") or {}),
        mcps_disponiveis=dict(meta.get("mcps_disponiveis") or {}),
        skills_disponiveis=tuple(meta.get("skills_disponiveis") or ()),
        gates=_gate(meta.get("gates")),
        sandbox=_sandbox(meta.get("sandbox")),
        notificacoes=tuple(_destino(d) for d in meta.get("notificacoes") or ()),
        isolamento=_isolamento(meta.get("isolamento", "regras")),
        timeout_turno_s=int(meta.get("timeout_turno_s", 1800)),
        retries_provedor=tuple(float(x) for x in meta.get("retries_provedor", (10, 60, 300))),
        limite_memoria_linhas=int(meta.get("limite_memoria_linhas", 200)),
        ociosidade_max_h=_opcional_float(meta.get("ociosidade_max_h", 4)),
        descricao=descricao,
    )


def spec_para_meta(s: Spec) -> dict[str, Any]:
    return {
        "id": s.id,
        "titulo": s.titulo,
        "status": s.status.value,
        "supervisor": s.supervisor,
        "dono": s.dono,
        "criada_em": s.criada_em.isoformat(),
        "branch": s.branch,
        "pr": {"url": s.pr.url, "status": s.pr.status},
        "custo_usd": round(s.custo_usd, 6),
        "tokens": s.tokens,
        "teto_extra_usd": s.teto_extra_usd,
        "bloqueada_orcamento": s.bloqueada_orcamento,
        "issue": s.issue,
    }


def spec_de_meta(meta: dict[str, Any], pasta: str, corpo: str) -> Spec:
    pr = meta.get("pr") or {}
    return Spec(
        id=meta["id"],
        titulo=meta["titulo"],
        status=StatusSpec(meta["status"]),
        supervisor=meta.get("supervisor"),
        dono=meta.get("dono"),
        criada_em=_data(meta["criada_em"]),
        pasta=pasta,
        pr=PullRequest(url=pr.get("url"), status=pr.get("status")),
        custo_usd=float(meta.get("custo_usd", 0.0)),
        tokens=int(meta.get("tokens", 0)),
        corpo=corpo,
        teto_extra_usd=float(meta.get("teto_extra_usd", 0.0)),
        bloqueada_orcamento=bool(meta.get("bloqueada_orcamento", False)),
        issue=_texto_opcional(meta.get("issue")),
    )


def tarefa_para_meta(t: Tarefa) -> dict[str, Any]:
    return {
        "id": t.id,
        "spec": t.spec,
        "titulo": t.titulo,
        "responsavel": t.responsavel,
        "revisor": t.revisor,
        "criada_por": t.criada_por,
        "depende_de": list(t.depende_de),
        "aguardando_revisao": t.aguardando_revisao,
        "bloqueio": t.bloqueio,
        "commit": t.commit,
        "sistema": t.sistema,
    }


def tarefa_de_meta(meta: dict[str, Any], status: StatusTarefa, corpo: str) -> Tarefa:
    return Tarefa(
        id=meta["id"],
        spec=meta["spec"],
        titulo=meta["titulo"],
        status=status,
        responsavel=meta.get("responsavel"),
        revisor=meta.get("revisor"),
        criada_por=meta.get("criada_por"),
        depende_de=tuple(meta.get("depende_de") or ()),
        aguardando_revisao=bool(meta.get("aguardando_revisao", False)),
        bloqueio=meta.get("bloqueio"),
        commit=meta.get("commit"),
        corpo=corpo,
        sistema=meta.get("sistema"),
    )


def mensagem_para_dict(m: Mensagem) -> dict[str, Any]:
    return {
        "id": m.id,
        "de": m.de,
        "para": m.para,
        "tipo": m.tipo.value,
        "texto": m.texto,
        "criada_em": m.criada_em.isoformat(),
        "urgente": m.urgente,
        "spec": m.spec,
        "tarefa": m.tarefa,
    }


def mensagem_de_dict(d: dict[str, Any]) -> Mensagem:
    return Mensagem(
        id=d["id"],
        de=d["de"],
        para=d["para"],
        tipo=TipoMensagem(d["tipo"]),
        texto=d["texto"],
        criada_em=_data(d["criada_em"]),
        urgente=bool(d.get("urgente", False)),
        spec=d.get("spec"),
        tarefa=d.get("tarefa"),
    )


def demanda_para_meta(d: Demanda) -> dict[str, Any]:
    return {
        "titulo": d.titulo,
        "prioridade": d.prioridade,
        "origem": d.origem,
        "criada_em": d.criada_em.isoformat(),
        "spec": d.spec,
        "issue": d.issue,
    }


def demanda_de_meta(arquivo: str, meta: dict[str, Any], texto: str) -> Demanda:
    return Demanda(
        arquivo=arquivo,
        titulo=meta.get("titulo") or Path(arquivo).stem,
        texto=texto,
        origem=meta.get("origem", "arquivo"),
        criada_em=_data(meta["criada_em"]) if meta.get("criada_em") else datetime.now().astimezone(),
        prioridade=meta.get("prioridade", "normal"),
        spec=meta.get("spec"),
        issue=_texto_opcional(meta.get("issue")),
    )


def _texto_opcional(valor: Any) -> str | None:
    return None if valor in (None, "") else str(valor)


def _opcional_float(valor: Any) -> float | None:
    return None if valor is None else float(valor)


def _isolamento(valor: Any) -> str:
    nivel = str(valor or "regras").strip().lower()
    if nivel not in ("nenhum", "regras", "sandbox"):
        raise ValueError(f"isolamento '{valor}' inválido: use nenhum, regras ou sandbox")
    return nivel
