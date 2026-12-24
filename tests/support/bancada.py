"""Bancada: as ferramentas da fábrica e o fluxo real de spec (git, gates, host local), sem orquestrador.

Os testes fazem o papel das personas chamando as ferramentas diretamente, em sequência e sem concorrência:

    s = b.spec("Parser")
    t = b.tarefa(s, "Ler YAML")
    resposta = await b.executar(s, t, "ler.py", "ler = 1\n")   # Diego faz, Sofia integra
    await b.f.revisar_pr(b.otto, s, "aprovar", "ok")

Use a Bancada para regras do fluxo de spec (integração, gates, sincronização, PR). Para testar quem acorda
quem e quando, use o orquestrador com roteiros (`tests.support.orquestracao`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dark_factory.domain.models import Persona
from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.host_svc import escolher_host
from dark_factory.mcp_server.tools import FerramentasFabrica, _nome_wt
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.spec_flow import FluxoDeSpec
from dark_factory.store.factory_store import FactoryStore
from tests.support.dubles import CorreioMemoria
from tests.support.equipe import DIEGO, OTTO, SOFIA, fabrica_com_equipe
from tests.support.git import arquivo_na_main, commit_externo, commitar, log_main, pasta_de_trabalho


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
    """As ferramentas MCP da fábrica, chamadas em processo."""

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

    @property
    def sofia(self) -> Persona:
        return self.store.obter_persona(SOFIA)

    @property
    def diego(self) -> Persona:
        return self.store.obter_persona(DIEGO)

    @property
    def otto(self) -> Persona:
        return self.store.obter_persona(OTTO)

    def spec(self, titulo: str) -> str:
        """Sofia cria uma spec; devolve o id."""
        self.f.criar_spec(self.sofia, titulo, "demanda", "objetivo", "pronto")
        return self.store.listar_specs()[-1].id

    def tarefa(self, spec_id: str, titulo: str, responsavel: str = "Diego") -> str:
        """Sofia cria uma tarefa na spec; devolve o id."""
        self.f.criar_tarefa(self.sofia, spec_id, titulo, "faça", "pronto", responsavel=responsavel)
        return self.store.listar_tarefas(spec_id)[-1].id

    async def iniciar(self, spec_id: str, tarefa_id: str) -> Path:
        """Diego inicia a tarefa; devolve o worktree dele."""
        return pasta_de_trabalho(await self.f.iniciar_tarefa(self.diego, spec_id, tarefa_id))

    async def executar(self, spec_id: str, tarefa_id: str, arquivo: str, conteudo: str) -> str:
        """Diego inicia, commita `arquivo` no worktree e reporta; Sofia integra. Devolve a resposta da integração."""
        commitar(await self.iniciar(spec_id, tarefa_id), arquivo, conteudo)
        await self.f.reportar_conclusao(self.diego, spec_id, tarefa_id, "feito")
        return await self.f.integrar_tarefa(self.sofia, spec_id, tarefa_id)

    def worktree_do_diego(self, spec_id: str) -> Path:
        """Worktree do Diego na spec, mesmo antes de ele iniciar a tarefa."""
        return self.worktrees.pasta(spec_id, _nome_wt(self.diego))

    def commit_externo(self, arquivo: str, conteudo: str = "x = 1\n") -> None:
        """Alguém fora da fábrica commita `arquivo` na main do remoto (assunto `externo: <arquivo>`)."""
        commit_externo(self.remoto, self.tmp / f"fora-{arquivo.replace('/', '_')}", arquivo, conteudo)

    def log_remoto(self) -> list[str]:
        return log_main(self.remoto)

    def arquivo_remoto(self, caminho: str) -> str:
        return arquivo_na_main(self.remoto, caminho)
