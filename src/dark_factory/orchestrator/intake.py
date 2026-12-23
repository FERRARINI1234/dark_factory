from __future__ import annotations

import uuid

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
        for d in self.store.demandas_pendentes():
            texto = (
                f"Demanda nova ({d.origem}, prioridade {d.prioridade}): {d.titulo}\n\n{d.texto}\n\n"
                "Transforme em spec (criar_spec), quebre em tarefas e delegue à equipe."
            )
            self.correio.entregar(
                Mensagem(str(uuid.uuid4()), "usuario", supervisor, TipoMensagem.SISTEMA, texto, agora())
            )
            self.store.aceitar_demanda(d)
            entregues += 1
        if entregues:
            self.store.commit(f"demandas: {entregues} aceita(s)")
        return entregues
