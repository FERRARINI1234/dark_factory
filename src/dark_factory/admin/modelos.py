"""Modelos de equipe prontos (feature, bugfix, refatoracao): personas com hierarquia e papéis da fábrica.

Cada modelo é um YAML em `admin/modelos/` com uma parte de `fabrica` (campos que sobrescrevem os da fábrica) e a
lista de `personas`. Uma persona aponta para o chefe pela `chave` e pode ter um `papel` (supervisor, revisor_pr
ou qa). Os agentes-base que o modelo usa vêm de `admin/templates` (MIT) e são copiados se a fábrica não os tiver.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field, replace
from importlib import resources
from typing import Any

import yaml

from dark_factory.admin.service import AdminService, GestaoInvalida
from dark_factory.domain.models import Persona, Provedor
from dark_factory.store.factory_store import FactoryStore

PAPEIS = ("supervisor", "revisor_pr", "qa")
CAMPOS_DA_FABRICA = frozenset({"paralelismo_max", "comando_qa", "ociosidade_max_h", "isolamento", "timeout_turno_s"})
CAMPOS_DA_PERSONA = frozenset(
    {
        "nome",
        "funcao",
        "provedor",
        "modelo",
        "agente_base",
        "pode_criar_personas",
        "max_subordinados",
        "quem_sou",
        "skills",
        "mcps",
        "janela_contexto_max",
        "personalidade",
    }
)


@dataclass(frozen=True)
class Modelo:
    nome: str
    descricao: str
    fabrica: dict[str, Any] = field(default_factory=dict)
    personas: tuple[dict[str, Any], ...] = ()


def _pasta() -> Any:
    return resources.files("dark_factory.admin").joinpath("modelos")


def listar_modelos() -> list[Modelo]:
    return [
        carregar_modelo(a.name.removesuffix(".yaml"))
        for a in sorted(_pasta().iterdir(), key=lambda a: a.name)
        if a.name.endswith(".yaml")
    ]


def carregar_modelo(nome: str) -> Modelo:
    arquivo = _pasta().joinpath(f"{nome}.yaml")
    if not arquivo.is_file():
        disponiveis = ", ".join(m.removesuffix(".yaml") for m in sorted(a.name for a in _pasta().iterdir()))
        raise GestaoInvalida(f"modelo de equipe '{nome}' não existe (disponíveis: {disponiveis})")
    bruto = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    modelo = Modelo(
        nome, bruto.get("descricao", ""), dict(bruto.get("fabrica") or {}), tuple(bruto.get("personas") or ())
    )
    _validar(modelo)
    return modelo


def _validar(modelo: Modelo) -> None:
    chaves: set[str] = set()
    for p in modelo.personas:
        if p.get("superior") and p["superior"] not in chaves:
            raise GestaoInvalida(f"{modelo.nome}: o chefe '{p['superior']}' precisa vir antes de '{p.get('chave')}'")
        if p.get("papel") and p["papel"] not in PAPEIS:
            raise GestaoInvalida(f"{modelo.nome}: papel '{p['papel']}' inválido (use {', '.join(PAPEIS)})")
        chaves.add(p["chave"])
    if invalidos := set(modelo.fabrica) - CAMPOS_DA_FABRICA:
        raise GestaoInvalida(f"{modelo.nome}: campos de fábrica não suportados: {', '.join(sorted(invalidos))}")


def _copiar_agente(store: FactoryStore, nome: str) -> None:
    alvo = store.raiz / "agentes" / f"{nome}.md"
    origem = resources.files("dark_factory.admin").joinpath("templates", f"{nome}.md")
    if alvo.exists() or not origem.is_file():
        return
    alvo.parent.mkdir(parents=True, exist_ok=True)
    with resources.as_file(origem) as caminho:
        shutil.copyfile(caminho, alvo)


def aplicar_modelo(store: FactoryStore, nome: str) -> list[Persona]:
    """Contrata as personas do modelo e preenche os papéis da fábrica. Papel já ocupado não é substituído: a persona
    que o ocupa assume a chave do modelo (as do modelo que a teriam como chefe ficam abaixo dela). Devolve as
    personas contratadas."""
    modelo = carregar_modelo(nome)
    for p in modelo.personas:
        _copiar_agente(store, p["agente_base"])
    store.commit(f"agentes-base do modelo {nome}")
    admin = AdminService(store)
    fabrica = store.carregar_fabrica()
    uuids: dict[str, str] = {}
    papeis: dict[str, str] = {}
    contratadas: list[Persona] = []
    for p in modelo.personas:
        papel = p.get("papel")
        ocupante = getattr(fabrica, papel) if papel else None
        if ocupante:
            uuids[p["chave"]] = ocupante
            continue
        campos = {k: v for k, v in p.items() if k in CAMPOS_DA_PERSONA}
        campos.setdefault("provedor", Provedor.CLAUDE.value)
        persona = admin.criar_persona(criado_por="modelo:" + nome, superior=uuids.get(p.get("superior", "")), **campos)
        uuids[p["chave"]] = persona.uuid
        contratadas.append(persona)
        if papel:
            papeis[papel] = persona.uuid
    mudancas: dict[str, Any] = {**papeis, **modelo.fabrica}
    store.salvar_fabrica(replace(store.carregar_fabrica(), **mudancas))
    store.commit(f"fábrica: modelo de equipe {nome} ({len(contratadas)} persona(s))")
    return contratadas
