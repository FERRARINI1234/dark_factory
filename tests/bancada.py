"""Bancada de teste do fluxo real (ferramentas + FluxoDeSpec + host local) sem sessões de LLM."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from dark_factory.domain.models import Persona
from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.host_svc import escolher_host
from dark_factory.mcp_server.tools import FerramentasFabrica
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.spec_flow import FluxoDeSpec
from dark_factory.store.factory_store import FactoryStore
from tests.fakes import DIEGO, OTTO, SOFIA, CorreioMemoria, commitar, fabrica_com_equipe


@dataclass
class Bancada:
    store: FactoryStore
    remoto: Path
    tmp: Path
    worktrees: Worktrees
    integracao: Integracao
    correio: CorreioMemoria
    fluxo: FluxoDeSpec
    f: FerramentasFabrica

    @classmethod
    async def montar(cls, tmp: Path, remoto: Path) -> Bancada:
        store = fabrica_com_equipe(tmp / "fab", remoto)
        wt = Worktrees(store.raiz)
        await wt.clonar(str(remoto))
        integ, correio, eventos = Integracao(wt), CorreioMemoria(), EventBus()
        fluxo = FluxoDeSpec(store, wt, escolher_host(store.carregar_fabrica()), correio, eventos, integ)
        return cls(
            store, remoto, tmp, wt, integ, correio, fluxo, FerramentasFabrica(store, wt, integ, correio, fluxo, eventos)
        )

    def p(self, uuid: str) -> Persona:
        return self.store.obter_persona(uuid)

    @property
    def sofia(self) -> Persona:
        return self.p(SOFIA)

    @property
    def diego(self) -> Persona:
        return self.p(DIEGO)

    @property
    def otto(self) -> Persona:
        return self.p(OTTO)

    def spec(self, titulo: str) -> str:
        self.f.criar_spec(self.sofia, titulo, "demanda", "objetivo", "pronto")
        return self.store.listar_specs()[-1].id

    def tarefa(self, spec_id: str, titulo: str, responsavel: str = "Diego") -> str:
        self.f.criar_tarefa(self.sofia, spec_id, titulo, "faça", "pronto", responsavel=responsavel)
        return self.store.listar_tarefas(spec_id)[-1].id

    async def executar(self, spec_id: str, tarefa_id: str, arquivo: str, conteudo: str) -> str:
        """Diego inicia, commita no worktree e reporta; Sofia integra. Devolve a resposta de integrar_tarefa."""
        texto = await self.f.iniciar_tarefa(self.diego, spec_id, tarefa_id)
        pasta = Path(texto.split("Trabalhe em: ")[1].split(" (branch")[0])
        commitar(pasta, arquivo, conteudo)
        self.f.reportar_conclusao(self.diego, spec_id, tarefa_id, "feito")
        return await self.f.integrar_tarefa(self.sofia, spec_id, tarefa_id)

    def commit_externo(self, arquivo: str, conteudo: str) -> None:
        """Alguém fora da fábrica commita na main do remoto."""
        fora = self.tmp / f"fora-{arquivo.replace('/', '_')}"
        subprocess.run(["git", "clone", "-q", str(self.remoto), str(fora)], check=True)
        commitar(fora, arquivo, conteudo)
        subprocess.run(["git", "push", "-q", "origin", "main"], cwd=fora, check=True)

    def log_remoto(self) -> list[str]:
        saida = subprocess.run(
            ["git", "log", "--format=%s", "main"], cwd=self.remoto, capture_output=True, text=True, check=True
        )
        return saida.stdout.splitlines()

    def arquivo_remoto(self, caminho: str) -> str:
        return subprocess.run(
            ["git", "show", f"main:{caminho}"], cwd=self.remoto, capture_output=True, text=True, check=True
        ).stdout
