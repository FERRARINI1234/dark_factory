from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from dark_factory.domain.models import Fabrica, Mensagem, Persona, Provedor
from dark_factory.store.factory_store import FactoryStore

AGENTE = "---\nname: python-developer\ndescription: dev\n---\nEscreva testes.\n"


class CorreioMemoria:
    def __init__(self) -> None:
        self.mensagens: list[Mensagem] = []

    def entregar(self, mensagem: Mensagem) -> None:
        self.mensagens.append(mensagem)


class FluxoNulo:
    def __init__(self) -> None:
        self.mudancas: list[str] = []
        self.revisoes: list[tuple[str, bool, str]] = []

    async def apos_mudanca_de_tarefa(self, spec_id: str) -> None:
        self.mudancas.append(spec_id)

    async def apos_revisao_de_pr(self, spec_id: str, aprovado: bool, comentarios: str) -> None:
        self.revisoes.append((spec_id, aprovado, comentarios))


def persona(nome: str, uuid: str, superior: str | None = None, **kw: Any) -> Persona:
    base = Persona(
        uuid=uuid,
        nome=nome,
        funcao="Dev",
        provedor=Provedor.CLAUDE,
        modelo="claude-haiku-5-5",
        agente_base="python-developer",
        superior=superior,
    )
    return replace(base, **kw)


SOFIA = "aaaaaaaa-0000-0000-0000-000000000001"
DIEGO = "bbbbbbbb-0000-0000-0000-000000000002"
OTTO = "cccccccc-0000-0000-0000-000000000003"


def fabrica_com_equipe(raiz: Path, repo_remoto: Path) -> FactoryStore:
    store = FactoryStore.criar(
        Fabrica(raiz=raiz, nome="Teste", repo_alvo=str(repo_remoto), supervisor=SOFIA, revisor_pr=OTTO)
    )
    (raiz / "agentes" / "python-developer.md").write_text(AGENTE)
    store.salvar_persona(persona("Sofia", SOFIA, pode_criar_personas=True, funcao="Supervisora"))
    store.salvar_persona(persona("Diego", DIEGO, SOFIA))
    store.salvar_persona(persona("Otto", OTTO, SOFIA, funcao="Revisor de PR"))
    store.commit("equipe")
    return store


def commitar(pasta: Path, arquivo: str, conteudo: str) -> None:
    (pasta / arquivo).write_text(conteudo)
    subprocess.run(["git", "add", "-A"], cwd=pasta, check=True)
    subprocess.run(
        ["git", "-c", "user.name=d", "-c", "user.email=d@d", "commit", "-q", "-m", "wip"], cwd=pasta, check=True
    )
