from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from dark_factory.admin.service import AdminService, GestaoInvalida
from dark_factory.api.deps import orquestrador
from dark_factory.catalog.agents import AgenteNaoEncontrado, Catalogo
from dark_factory.domain.models import Mensagem, TipoMensagem
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.isolamento import Nivel, nivel_efetivo
from dark_factory.store.codec import persona_para_meta
from dark_factory.store.factory_store import NaoEncontrado, agora

router = APIRouter(prefix="/api")
Orq = Annotated[Orquestrador, Depends(orquestrador)]


class DadosPersona(BaseModel):
    nome: str | None = None
    funcao: str | None = None
    provedor: str | None = None
    modelo: str | None = None
    agente_base: str | None = None
    superior: str | None = None
    skills: list[str] | None = None
    mcps: list[str] | None = None
    janela_contexto_max: int | None = None
    pode_criar_personas: bool | None = None
    max_subordinados: int | None = None
    ativo: bool | None = None
    quem_sou: str | None = None
    personalidade: str | None = None


class TextoAgente(BaseModel):
    texto: str


class Duplicacao(BaseModel):
    sufixo: str


class MensagemChat(BaseModel):
    texto: str
    urgente: bool = False


def _persona_api(orq: Orquestrador, uuid_persona: str) -> dict[str, Any]:
    p = orq.store.obter_persona(uuid_persona)
    estado = orq.telemetria.foto().get(p.uuid, {})
    return {
        **persona_para_meta(p),
        "quem_sou": p.quem_sou,
        "personalidade": p.personalidade,
        "isolamento": nivel_efetivo(Nivel(orq.store.carregar_fabrica_commitada().isolamento), p.provedor.value).value,
        "estado": estado,
    }


@router.get("/personas")
async def personas(orq: Orq) -> list[dict[str, Any]]:
    return [_persona_api(orq, p.uuid) for p in orq.store.listar_personas()]


@router.get("/personas/{uuid_persona}")
async def persona(orq: Orq, uuid_persona: str) -> dict[str, Any]:
    try:
        dados = _persona_api(orq, uuid_persona)
    except NaoEncontrado as exc:
        raise HTTPException(404, "persona não encontrada") from exc
    pasta = next(orq.store.raiz.joinpath("personas").glob(f"{uuid_persona}-*"))
    dados["arquivos"] = {
        nome: (pasta / nome).read_text(encoding="utf-8") for nome in ("PERSONA.md", "MEMORIA.md", "TAREFAS.md")
    }
    return dados


def _sem_nulos(d: DadosPersona) -> dict[str, Any]:
    return {k: v for k, v in d.model_dump().items() if v is not None}


@router.post("/personas", status_code=201)
async def criar_persona(orq: Orq, d: DadosPersona) -> dict[str, Any]:
    try:
        p = AdminService(orq.store).criar_persona(**_sem_nulos(d))
    except (GestaoInvalida, AgenteNaoEncontrado, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    orq.eventos.publicar("persona", persona=p.uuid, acao="criada")
    return _persona_api(orq, p.uuid)


@router.patch("/personas/{uuid_persona}")
async def editar_persona(orq: Orq, uuid_persona: str, d: DadosPersona) -> dict[str, Any]:
    try:
        AdminService(orq.store).editar_persona(uuid_persona, **_sem_nulos(d))
    except NaoEncontrado as exc:
        raise HTTPException(404, "persona não encontrada") from exc
    except (GestaoInvalida, AgenteNaoEncontrado, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if d.ativo is False:
        await orq.supervisor.encerrar(uuid_persona)  # desativada não segue trabalhando
    orq.eventos.publicar("persona", persona=uuid_persona, acao="editada")
    return _persona_api(orq, uuid_persona)


@router.get("/personas/{uuid_persona}/chat")
async def conversa(orq: Orq, uuid_persona: str) -> list[dict[str, str]]:
    return orq.supervisor.conversa(uuid_persona)


@router.post("/personas/{uuid_persona}/retomar", status_code=202)
async def retomar_persona(orq: Orq, uuid_persona: str) -> dict[str, str]:
    """Destrava a persona e retoma a sessão de onde parou."""
    try:
        p = orq.store.obter_persona(uuid_persona)
    except NaoEncontrado as exc:
        raise HTTPException(404, "persona não encontrada") from exc
    await orq.supervisor.retomar_persona(p.uuid)
    return {"status": "retomada", "persona": p.nome}


@router.post("/personas/{uuid_persona}/chat", status_code=202)
async def falar(orq: Orq, uuid_persona: str, m: MensagemChat) -> dict[str, str]:
    try:
        orq.store.obter_persona(uuid_persona)
    except NaoEncontrado as exc:
        raise HTTPException(404, "persona não encontrada") from exc
    orq.mailbox.entregar(
        Mensagem(str(uuid.uuid4()), "usuario", uuid_persona, TipoMensagem.MENSAGEM, m.texto, agora(), urgente=m.urgente)
    )
    return {"status": "entregue"}


def _catalogo(orq: Orquestrador) -> Catalogo:
    return Catalogo(orq.store.carregar_fabrica())


@router.get("/agentes")
async def agentes(orq: Orq) -> list[dict[str, Any]]:
    todas = orq.store.listar_personas()
    return [
        {
            "nome": a.nome,
            "descricao": a.descricao,
            "caminho": str(a.caminho),
            "origem": a.origem,
            "usado_por": [p.nome for p in Catalogo.usado_por(a, todas)],
        }
        for a in _catalogo(orq).listar()
    ]


@router.get("/agentes/{nome}")
async def agente(orq: Orq, nome: str) -> dict[str, Any]:
    try:
        a = _catalogo(orq).resolver(nome)
    except AgenteNaoEncontrado as exc:
        raise HTTPException(404, "agente não encontrado") from exc
    usado = [p.nome for p in Catalogo.usado_por(a, orq.store.listar_personas())]
    return {"nome": a.nome, "caminho": str(a.caminho), "origem": a.origem, "texto": a.texto, "usado_por": usado}


@router.put("/agentes/{nome}")
async def salvar_agente(orq: Orq, nome: str, t: TextoAgente) -> dict[str, str]:
    cat = _catalogo(orq)
    try:
        a = cat.salvar_texto(cat.resolver(nome), t.texto)
    except AgenteNaoEncontrado as exc:
        raise HTTPException(404, "agente não encontrado") from exc
    except ValueError as exc:
        raise HTTPException(422, f"frontmatter inválido: {exc}") from exc
    return {"nome": a.nome, "caminho": str(a.caminho)}


@router.post("/agentes/{nome}/duplicar", status_code=201)
async def duplicar_agente(orq: Orq, nome: str, d: Duplicacao) -> dict[str, str]:
    cat = _catalogo(orq)
    try:
        a = cat.duplicar(cat.resolver(nome), d.sufixo)
    except AgenteNaoEncontrado as exc:
        raise HTTPException(404, "agente não encontrado") from exc
    return {"nome": a.nome, "caminho": str(a.caminho)}
