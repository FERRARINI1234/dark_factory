"""Linha do tempo de cada spec: os eventos do fluxo com `spec`, gravados em `.runtime/linhas/<SPEC>.jsonl`."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from dark_factory.orchestrator.events import Evento
from dark_factory.store import jsonl_io

TIPOS_DO_FLUXO = frozenset({"spec", "tarefa", "gate", "revisao", "qa", "aprovacao", "orcamento", "custo_spec"})
"""O que entra na linha do tempo. Mensagens, traces e status de persona ficam de fora: são ruído aqui."""


class LinhaDoTempo:
    def __init__(self, runtime: Path) -> None:
        self.pasta = runtime / "linhas"

    def gravar(self, evento: Evento) -> None:
        spec = evento.dados.get("spec")
        if evento.tipo not in TIPOS_DO_FLUXO or not spec:
            return
        jsonl_io.acrescentar(
            self.pasta / f"{str(spec).upper()}.jsonl",
            {"tipo": evento.tipo, "em": evento.em.isoformat(), **evento.dados},
        )

    def da_spec(self, spec_id: str) -> list[dict[str, Any]]:
        return list(jsonl_io.ler(self.pasta / f"{spec_id.upper()}.jsonl"))

    def todas(self) -> Iterator[dict[str, Any]]:
        for arq in sorted(self.pasta.glob("*.jsonl")) if self.pasta.exists() else []:
            yield from jsonl_io.ler(arq)
