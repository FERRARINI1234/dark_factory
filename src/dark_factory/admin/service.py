from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from dark_factory.catalog.agents import Catalogo
from dark_factory.domain.models import Demanda, Persona, Provedor
from dark_factory.store.factory_store import FactoryStore, agora


class GestaoInvalida(ValueError):
    pass


CAMPOS_EDITAVEIS = {
    "nome",
    "funcao",
    "superior",
    "provedor",
    "modelo",
    "agente_base",
    "skills",
    "mcps",
    "janela_contexto_max",
    "pode_criar_personas",
    "max_subordinados",
    "ativo",
    "quem_sou",
    "personalidade",
}


class AdminService:
    """Gestão de personas, agentes e demandas. Usado pela CLI, pela API, pelo MCP de administração
    e pela ferramenta criar_persona das próprias personas."""

    def __init__(self, store: FactoryStore) -> None:
        self.store = store

    @property
    def catalogo(self) -> Catalogo:
        return Catalogo(self.store.carregar_fabrica())

    def _validar(self, persona: Persona) -> None:
        if not persona.nome.strip() or not persona.funcao.strip():
            raise GestaoInvalida("nome e função são obrigatórios")
        if persona.superior and persona.superior not in {p.uuid for p in self.store.listar_personas()}:
            raise GestaoInvalida(f"superior {persona.superior} não existe")
        if persona.superior == persona.uuid:
            raise GestaoInvalida("uma persona não pode ser chefe de si mesma")
        self.catalogo.resolver(persona.agente_base)

    def criar_persona(self, criado_por: str | None = None, **campos: Any) -> Persona:
        campos.setdefault("uuid", str(uuid.uuid4()))
        campos["provedor"] = Provedor(campos["provedor"])
        campos["skills"] = tuple(campos.get("skills") or ())
        campos["mcps"] = tuple(campos.get("mcps") or ())
        persona = Persona(criado_por=criado_por, **campos)
        self._validar(persona)
        self.store.salvar_persona(persona)
        self.store.commit(f"persona: contrata {persona.nome} ({persona.funcao})")
        return persona

    def editar_persona(self, uuid_persona: str, **mudancas: Any) -> Persona:
        invalidos = set(mudancas) - CAMPOS_EDITAVEIS
        if invalidos:
            raise GestaoInvalida(f"campos não editáveis: {', '.join(sorted(invalidos))}")
        if "provedor" in mudancas:
            mudancas["provedor"] = Provedor(mudancas["provedor"])
        for campo in ("skills", "mcps"):
            if campo in mudancas:
                mudancas[campo] = tuple(mudancas[campo])
        persona = replace(self.store.obter_persona(uuid_persona), **mudancas)
        self._validar(persona)
        self.store.salvar_persona(persona)
        self.store.commit(f"persona: edita {persona.nome}")
        return persona

    def subordinados(self, uuid_persona: str) -> list[Persona]:
        return [p for p in self.store.listar_personas() if p.superior == uuid_persona and p.ativo]

    def registrar_demanda(
        self, titulo: str, texto: str, origem: str, prioridade: str = "normal", issue: str | None = None
    ) -> Demanda:
        demanda = self.store.registrar_demanda(
            Demanda(
                arquivo="",
                titulo=titulo,
                texto=texto,
                origem=origem,
                criada_em=agora(),
                prioridade=prioridade,
                issue=issue,
            )
        )
        self.store.commit(f"demanda: {titulo}")
        return demanda
