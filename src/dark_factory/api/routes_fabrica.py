from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dark_factory.admin.service import AdminService
from dark_factory.api.deps import orquestrador
from dark_factory.orchestrator.orcamento import OrcamentoInvalido
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.spec_flow import DecisaoInvalida
from dark_factory.store.codec import spec_para_meta, tarefa_para_meta
from dark_factory.store.factory_store import NaoEncontrado
from dark_factory.telemetry.linha_do_tempo import linha_com_custo
from dark_factory.telemetry.metricas import Metricas, intervalo
from dark_factory.telemetry.pricing import modelos_sugeridos

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]
OCULTOS = {".git", ".runtime", "repo", "__pycache__"}


class NovaDemanda(BaseModel):
    titulo: str
    texto: str
    prioridade: str = "normal"


@router.get("/fabrica")
async def fabrica(orq: Orq) -> dict[str, Any]:
    f = orq.store.carregar_fabrica()
    return {
        "nome": f.nome,
        "descricao": f.descricao,
        "repo_alvo": f.repo_alvo,
        "branch_base": f.branch_base,
        "supervisor": f.supervisor,
        "revisor_pr": f.revisor_pr,
        "aprovacao": f.aprovacao,
        "qa": f.qa,
        "comando_qa": f.comando_qa,
        "paralelismo_max": f.paralelismo_max,
        "teto_gasto_usd": orq.freios.teto_usd,
        "pausada": orq.freios.pausada,
        "motivo": orq.freios.motivo,
        "custo_total_usd": round(orq.telemetria.custo_total, 4),
        "skills_disponiveis": list(f.skills_disponiveis),
        "mcps_disponiveis": sorted(f.mcps_disponiveis),
        "modelos_sugeridos": modelos_sugeridos(f.precos_usd_por_mtok),
    }


@router.get("/specs/{spec_id}/linha-do-tempo")
async def linha_do_tempo(orq: Orq, spec_id: str) -> list[dict[str, Any]]:
    """Eventos da spec em ordem, com o custo acumulado até cada um."""
    try:
        orq.store.obter_spec(spec_id.upper())
    except NaoEncontrado as exc:
        raise HTTPException(404, f"spec {spec_id} não existe") from exc
    return linha_com_custo(orq.store.runtime, spec_id.upper())


class DecisaoDono(BaseModel):
    aprovar: bool
    motivos: list[str] = []


@router.post("/specs/{spec_id}/aprovacao")
async def aprovacao(orq: Orq, spec_id: str, d: DecisaoDono) -> dict[str, Any]:
    """Modo de aprovação `dono`: aprova (merge) ou reprova (cada motivo vira uma tarefa)."""
    try:
        orq.store.obter_spec(spec_id.upper())
        criadas = await orq.fluxo.apos_decisao_do_dono(spec_id.upper(), d.aprovar, d.motivos)
    except NaoEncontrado as exc:
        raise HTTPException(404, f"spec {spec_id} não existe") from exc
    except DecisaoInvalida as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"status": orq.store.obter_spec(spec_id.upper()).status.value, "tarefas": criadas}


class Liberacao(BaseModel):
    mais_usd: float


@router.post("/specs/{spec_id}/liberar")
async def liberar(orq: Orq, spec_id: str, d: Liberacao) -> dict[str, Any]:
    """Soma ao teto de gasto da spec; abaixo do novo teto, ela volta a andar."""
    try:
        teto = orq.orcamento.liberar(spec_id.upper(), d.mais_usd)
    except NaoEncontrado as exc:
        raise HTTPException(404, f"spec {spec_id} não existe") from exc
    except OrcamentoInvalido as exc:
        raise HTTPException(409, str(exc)) from exc
    spec = orq.store.obter_spec(spec_id.upper())
    return {"teto_usd": teto, "bloqueada_orcamento": spec.bloqueada_orcamento}


@router.get("/metricas")
async def metricas(orq: Orq, desde: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """Por persona, modelo e provedor; `desde` como 7d, 24h ou 30m."""
    try:
        corte = intervalo(desde)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Metricas(orq.store.runtime, orq.store.listar_personas()).calcular(corte)


@router.post("/pausar")
async def pausar(orq: Orq) -> dict[str, bool]:
    orq.pausar()
    return {"pausada": True}


@router.post("/retomar")
async def retomar(orq: Orq) -> dict[str, bool]:
    orq.retomar()
    return {"pausada": False}


@router.post("/demandas", status_code=201)
async def nova_demanda(orq: Orq, d: NovaDemanda) -> dict[str, Any]:
    demanda = AdminService(orq.store).registrar_demanda(d.titulo, d.texto, origem="ui", prioridade=d.prioridade)
    entregues = orq.intake.entregar_pendentes()
    return {"arquivo": demanda.arquivo, "entregues": entregues}


@router.get("/specs")
async def specs(orq: Orq) -> list[dict[str, Any]]:
    saida = []
    for s in orq.store.listar_specs():
        tarefas = orq.store.listar_tarefas(s.id)
        saida.append(
            {
                **spec_para_meta(s),
                "tarefas": [{**tarefa_para_meta(t), "status": t.status.value, "corpo": t.corpo} for t in tarefas],
            }
        )
    return saida


def _dentro(raiz: Path, relativo: str) -> Path:
    alvo = (raiz / relativo).resolve()
    if not alvo.is_relative_to(raiz.resolve()):
        raise HTTPException(400, "caminho fora da fábrica")
    return alvo


def _arvore(pasta: Path, raiz: Path, profundidade: int) -> list[dict[str, Any]]:
    itens: list[dict[str, Any]] = []
    for p in sorted(pasta.iterdir(), key=lambda x: (x.is_file(), x.name)):
        if p.name in OCULTOS or p.name == ".gitkeep":
            continue
        item: dict[str, Any] = {"nome": p.name, "caminho": str(p.relative_to(raiz)), "pasta": p.is_dir()}
        if p.is_dir() and profundidade > 0:
            item["filhos"] = _arvore(p, raiz, profundidade - 1)
        itens.append(item)
    return itens


@router.get("/arquivos")
async def arquivos(orq: Orq, caminho: str = "", profundidade: int = 3) -> list[dict[str, Any]]:
    raiz = orq.store.raiz
    return _arvore(_dentro(raiz, caminho), raiz, min(profundidade, 6))


@router.get("/arquivo")
async def arquivo(orq: Orq, caminho: str) -> dict[str, str]:
    alvo = _dentro(orq.store.raiz, caminho)
    if not alvo.is_file() or alvo.suffix not in {".md", ".jsonl", ".json", ".yaml", ".yml", ".txt"}:
        raise HTTPException(404, "arquivo não encontrado ou tipo não exibível")
    return {"caminho": caminho, "conteudo": alvo.read_text(encoding="utf-8")}
