from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path


@dataclass(frozen=True, slots=True)
class EstadoSessao:
    """O que sobrevive à sessão e ao processo: como retomá-la e se a persona está travada."""

    sessao_id: str | None = None
    ultima_entrada: str | None = None
    tentativas: int = 0
    em_turno: bool = False  # True do envio até o fim do turno: se o processo morrer aqui, o turno se perdeu
    travada: bool = False
    motivo: str | None = None


class EstadoSessoes:
    """Um estado.json por persona em .runtime/sessoes/<uuid>/."""

    def __init__(self, runtime: Path) -> None:
        self.pasta = runtime / "sessoes"

    def _arquivo(self, uuid: str) -> Path:
        return self.pasta / uuid / "estado.json"

    def ler(self, uuid: str) -> EstadoSessao:
        arq = self._arquivo(uuid)
        if not arq.exists():
            return EstadoSessao()
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return EstadoSessao(**{k: v for k, v in dados.items() if k in EstadoSessao.__dataclass_fields__})

    def gravar(self, uuid: str, estado: EstadoSessao) -> None:
        arq = self._arquivo(uuid)
        arq.parent.mkdir(parents=True, exist_ok=True)
        temporario = arq.with_suffix(".tmp")
        temporario.write_text(json.dumps(asdict(estado), ensure_ascii=False), encoding="utf-8")
        temporario.replace(arq)

    def atualizar(self, uuid: str, **mudancas: object) -> EstadoSessao:
        novo = replace(self.ler(uuid), **mudancas)  # type: ignore[arg-type]
        self.gravar(uuid, novo)
        return novo

    def travadas(self) -> dict[str, str]:
        if not self.pasta.exists():
            return {}
        saida = {}
        for arq in self.pasta.glob("*/estado.json"):
            estado = self.ler(arq.parent.name)
            if estado.travada:
                saida[arq.parent.name] = estado.motivo or ""
        return saida
