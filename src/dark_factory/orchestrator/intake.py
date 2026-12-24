from __future__ import annotations

import uuid

from dark_factory.brain.grafo import Cerebro
from dark_factory.brain.historico import AVISO_CEREBRO_VAZIO, cerebro_vazio
from dark_factory.domain.models import Mensagem, TipoMensagem
from dark_factory.mcp_server.tools import Correio
from dark_factory.store.factory_store import FactoryStore, agora


class Intake:
    """Leva as demandas de demandas/entrada/ (UI, CLI, chat, arquivo, MCP admin) ao Supervisor."""

    def __init__(self, store: FactoryStore, correio: Correio) -> None:
        self.store = store
        self.correio = correio

    def entregar_pendentes(self) -> int:
        supervisor = self.store.carregar_fabrica().supervisor
        if not supervisor:
            return 0
        entregues = 0
        pendentes = self.store.demandas_pendentes()
        bootstrap = f"\n\n{AVISO_CEREBRO_VAZIO}" if pendentes and self._cerebro_vazio() else ""
        for d in pendentes:
            vinculo = (
                f'\n\nEla veio da issue {d.issue}: passe issue="{d.issue}" ao criar_spec, para o PR fechá-la.'
                if d.issue
                else ""
            )
            texto = (
                f"Demanda nova ({d.origem}, prioridade {d.prioridade}): {d.titulo}\n\n{d.texto}\n\n"
                f"Transforme em spec (criar_spec), quebre em tarefas e delegue à equipe.{vinculo}{bootstrap}"
            )
            self.correio.entregar(
                Mensagem(str(uuid.uuid4()), "usuario", supervisor, TipoMensagem.SISTEMA, texto, agora())
            )
            self.store.aceitar_demanda(d)
            entregues += 1
        if entregues:
            self.store.commit(f"demandas: {entregues} aceita(s)")
        return entregues

    def _cerebro_vazio(self) -> bool:
        fabrica = self.store.carregar_fabrica()
        return cerebro_vazio(Cerebro(self.store.raiz, fabrica.kbs_externas, fabrica.branch_base).recarregar())
