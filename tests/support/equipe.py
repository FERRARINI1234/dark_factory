"""Builders da equipe padrão dos testes.

Toda fábrica de teste nasce com três personas, sob o mesmo agente base `python-developer`:

- Sofia: supervisora, chefe de todos e única que pode criar personas;
- Diego: desenvolvedor, subordinado da Sofia;
- Otto: revisor de PR, subordinado da Sofia.

`RAFA` é um quarto UUID reservado para os testes que precisam de mais alguém na equipe.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from dark_factory.domain.models import Fabrica, Persona, Provedor
from dark_factory.store.factory_store import FactoryStore

SOFIA = "aaaaaaaa-0000-0000-0000-000000000001"
DIEGO = "bbbbbbbb-0000-0000-0000-000000000002"
OTTO = "cccccccc-0000-0000-0000-000000000003"
RAFA = "dddddddd-0000-0000-0000-000000000004"

AGENTE_PYTHON = "---\nname: python-developer\ndescription: dev\n---\nEscreva testes.\n"


def persona(nome: str, uuid: str, superior: str | None = None, **campos: Any) -> Persona:
    """Uma persona Claude com padrões sensatos; `campos` sobrescreve qualquer atributo de `Persona`."""
    base = Persona(
        uuid=uuid,
        nome=nome,
        funcao="Dev",
        provedor=Provedor.CLAUDE,
        modelo="claude-haiku-5-5",
        agente_base="python-developer",
        superior=superior,
    )
    return replace(base, **campos)


def fabrica_com_equipe(raiz: Path, repo_remoto: Path) -> FactoryStore:
    """Cria a fábrica em `raiz`, apontada para `repo_remoto`, com a equipe padrão já commitada.

    Não clona o repositório alvo; para isso use o fixture `fabrica_clonada`.
    """
    store = FactoryStore.criar(
        Fabrica(raiz=raiz, nome="Teste", repo_alvo=str(repo_remoto), supervisor=SOFIA, revisor_pr=OTTO)
    )
    (raiz / "agentes" / "python-developer.md").write_text(AGENTE_PYTHON)
    store.salvar_persona(persona("Sofia", SOFIA, pode_criar_personas=True, funcao="Supervisora"))
    store.salvar_persona(persona("Diego", DIEGO, SOFIA))
    store.salvar_persona(persona("Otto", OTTO, SOFIA, funcao="Revisor de PR"))
    store.commit("equipe")
    return store
