from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dark_factory.store import jsonl_io


@dataclass
class EstadoPersona:
    status: str = "ociosa"
    tarefa_atual: str | None = None
    contexto: int = 0
    tokens: int = 0
    custo_usd: float = 0.0
    segundos_ativa: float = 0.0
    turno_desde: datetime | None = None
    sessao_id: str | None = None


@dataclass
class Telemetria:
    """Índice em memória (estado ao vivo por persona e custo acumulado), reconstruído de .runtime/traces."""

    pasta: Path
    personas: dict[str, EstadoPersona] = field(default_factory=lambda: defaultdict(EstadoPersona))
    custo_por_spec: dict[str, float] = field(default_factory=lambda: defaultdict(float))

    @classmethod
    def carregar(cls, runtime: Path) -> Telemetria:
        t = cls(runtime / "traces")
        for arq in sorted(t.pasta.glob("*.jsonl")) if t.pasta.exists() else []:
            for span in jsonl_io.ler(arq):
                t._acumular(span)
        return t

    def _acumular(self, span: dict[str, Any]) -> None:
        estado = self.personas[span["persona"]]
        estado.tokens += int(span.get("tokens_in", 0)) + int(span.get("tokens_out", 0))
        estado.custo_usd += float(span.get("custo_usd", 0.0))
        estado.segundos_ativa += float(span.get("duracao_s", 0.0))
        if span.get("spec"):
            self.custo_por_spec[span["spec"]] += float(span.get("custo_usd", 0.0))

    def registrar_span(self, span: dict[str, Any]) -> None:
        span.setdefault("em", datetime.now().astimezone().isoformat())
        jsonl_io.acrescentar(self.pasta / f"{span['em'][:10]}.jsonl", span)
        self._acumular(span)

    @property
    def custo_total(self) -> float:
        return sum(e.custo_usd for e in self.personas.values())

    def foto(self) -> dict[str, dict[str, Any]]:
        return {
            uuid: {**asdict(e), "turno_desde": e.turno_desde.isoformat() if e.turno_desde else None}
            for uuid, e in self.personas.items()
        }
