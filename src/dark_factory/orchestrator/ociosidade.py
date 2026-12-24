"""Persona sem tarefa: fica aguardando ordens e, passado o limite da fábrica, o chefe é avisado uma vez."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from dark_factory.domain.models import Fabrica, Mensagem, Persona, StatusSpec, StatusTarefa, TipoMensagem
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.store.factory_store import FactoryStore

AGUARDANDO = "aguardando_ordens"
REMETENTE = "dark_factory"
ARQUIVO = "ociosidade.json"
SPECS_ENCERRADAS = (StatusSpec.MERGEADA,)


def tem_tarefa_aberta(store: FactoryStore, uuid: str) -> bool:
    """Responsável por alguma tarefa não concluída de uma spec ainda não mergeada."""
    for spec in store.listar_specs():
        if spec.status in SPECS_ENCERRADAS:
            continue
        if any(t.responsavel == uuid and t.status is not StatusTarefa.DONE for t in store.listar_tarefas(spec.id)):
            return True
    return False


def protegidas(fabrica: Fabrica) -> set[str]:
    """Quem não entra na contagem nem pode ser dispensado: o Supervisor e o revisor de PR."""
    return {u for u in (fabrica.supervisor, fabrica.revisor_pr, fabrica.qa) if u}


class Ociosidade:
    """Guarda em `.runtime/ociosidade.json` desde quando cada persona está sem tarefa aberta."""

    def __init__(self, store: FactoryStore, mailbox: Mailbox, eventos: EventBus) -> None:
        self.store = store
        self.mailbox = mailbox
        self.eventos = eventos
        self.arquivo = store.runtime / ARQUIVO

    def rotulo(self, uuid: str) -> str:
        """O estado de uma persona entre turnos: `aguardando_ordens` sem tarefa aberta, `ociosa` com tarefa."""
        return "ociosa" if tem_tarefa_aberta(self.store, uuid) else AGUARDANDO

    def verificar(self, agora: datetime) -> list[str]:
        """Atualiza a contagem de cada persona e avisa o chefe de quem passou do limite. Devolve os avisados."""
        fabrica = self.store.carregar_fabrica()
        dados = self._ler()
        intocaveis = protegidas(fabrica)
        avisadas: list[str] = []
        for p in self.store.listar_personas():
            if not p.ativo or p.uuid in intocaveis or tem_tarefa_aberta(self.store, p.uuid):
                dados.pop(p.uuid, None)
                continue
            registro = dados.setdefault(p.uuid, {"desde": agora.isoformat(), "avisado": False})
            horas = (agora - datetime.fromisoformat(registro["desde"])).total_seconds() / 3600
            if fabrica.ociosidade_max_h is not None and horas >= fabrica.ociosidade_max_h and not registro["avisado"]:
                registro["avisado"] = True
                self._avisar(p, horas)
                avisadas.append(p.uuid)
        self._gravar(dados)
        return avisadas

    def aguardando_desde(self, uuid: str) -> datetime | None:
        registro = self._ler().get(uuid)
        return datetime.fromisoformat(registro["desde"]) if registro else None

    def _avisar(self, p: Persona, horas: float) -> None:
        texto = (
            f"[dark_factory] {p.nome} aguarda ordens há {horas:.0f} h, sem tarefa. "
            f"Atribua uma tarefa a {p.nome} ou dispense com dispensar_persona."
        )
        self.eventos.publicar("persona", persona=p.uuid, status=AGUARDANDO, aviso="ociosidade", horas=round(horas, 1))
        if p.superior:
            self.mailbox.entregar(
                Mensagem(str(uuid4()), REMETENTE, p.superior, TipoMensagem.SISTEMA, texto, datetime.now().astimezone())
            )

    def _ler(self) -> dict[str, dict[str, Any]]:
        try:
            dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return dados if isinstance(dados, dict) else {}

    def _gravar(self, dados: dict[str, dict[str, Any]]) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
