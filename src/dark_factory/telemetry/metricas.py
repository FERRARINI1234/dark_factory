"""Métricas por persona, por modelo e por provedor, somadas dos spans e da linha do tempo das specs.

Tudo sai de arquivos em `.runtime`: funciona com a fábrica fora do ar.
- Executor: tarefas concluídas (integradas) e devoluções (pelo gate ou pelo revisor).
- Revisor: decisões tomadas e quantas foram aprovação (tarefa integrada ou PR aprovado).
- Gasto: custo, tokens e tempo de turno; o custo e o tempo por tarefa dividem esse gasto pelas concluídas.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dark_factory.domain.models import Persona
from dark_factory.store import jsonl_io
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo

AGRUPAMENTOS = ("persona", "modelo", "provedor")


@dataclass
class Linha:
    chave: str
    concluidas: int = 0
    devolucoes: int = 0
    decisoes: int = 0
    aprovacoes: int = 0
    custo_usd: float = 0.0
    tokens: int = 0
    segundos: float = 0.0

    @property
    def custo_por_tarefa(self) -> float | None:
        return self.custo_usd / self.concluidas if self.concluidas else None

    @property
    def minutos_por_tarefa(self) -> float | None:
        return self.segundos / 60 / self.concluidas if self.concluidas else None

    @property
    def taxa_aprovacao(self) -> float | None:
        return self.aprovacoes / self.decisoes if self.decisoes else None

    def como_dict(self) -> dict[str, Any]:
        return {
            "chave": self.chave,
            "concluidas": self.concluidas,
            "devolucoes": self.devolucoes,
            "decisoes": self.decisoes,
            "aprovacoes": self.aprovacoes,
            "taxa_aprovacao": self.taxa_aprovacao,
            "custo_usd": round(self.custo_usd, 6),
            "custo_por_tarefa": self.custo_por_tarefa,
            "minutos_por_tarefa": self.minutos_por_tarefa,
            "tokens": self.tokens,
            "segundos": round(self.segundos, 1),
        }


def intervalo(texto: str | None, agora: datetime | None = None) -> datetime | None:
    """`7d`, `24h` ou `30m` viram o instante de corte; vazio é desde o começo."""
    if not texto:
        return None
    unidades = {"d": "days", "h": "hours", "m": "minutes"}
    numero, unidade = texto[:-1], texto[-1:].lower()
    if unidade not in unidades or not numero.isdigit():
        raise ValueError(f"intervalo inválido: {texto!r} (use 7d, 24h ou 30m)")
    return (agora or datetime.now().astimezone()) - timedelta(**{unidades[unidade]: int(numero)})


class Metricas:
    def __init__(self, runtime: Path, personas: Iterable[Persona]) -> None:
        self.runtime = runtime
        self.personas = {p.uuid: p for p in personas}
        self._por: dict[str, dict[str, Linha]] = {a: {} for a in AGRUPAMENTOS}
        self._ultimo_modelo: dict[tuple[str, str], tuple[str, str]] = {}

    def calcular(self, desde: datetime | None = None) -> dict[str, list[dict[str, Any]]]:
        self._por = {a: {} for a in AGRUPAMENTOS}
        self._ultimo_modelo = {}
        for span in self._spans():
            if _depois(span, desde):
                self._somar_span(span)
        for evento in LinhaDoTempo(self.runtime).todas():
            if _depois(evento, desde):
                self._somar_evento(evento)
        return {
            a: [linha.como_dict() for linha in sorted(grupo.values(), key=lambda x: x.chave)]
            for a, grupo in self._por.items()
        }

    def _spans(self) -> Iterable[dict[str, Any]]:
        pasta = self.runtime / "traces"
        for arq in sorted(pasta.glob("*.jsonl")) if pasta.exists() else []:
            yield from jsonl_io.ler(arq)

    def _chaves(self, uuid: str, modelo: str | None = None, provedor: str | None = None) -> dict[str, str]:
        persona = self.personas.get(uuid)
        return {
            "persona": persona.nome if persona else uuid[:8],
            "modelo": modelo or (persona.modelo if persona else "?"),
            "provedor": provedor or (persona.provedor.value if persona else "?"),
        }

    def _linhas(self, chaves: dict[str, str]) -> list[Linha]:
        return [self._por[a].setdefault(chaves[a], Linha(chaves[a])) for a in AGRUPAMENTOS]

    def _somar_span(self, span: dict[str, Any]) -> None:
        if span.get("tarefa"):
            self._ultimo_modelo[(span["persona"], span["tarefa"])] = (span.get("modelo", ""), span.get("provedor", ""))
        for linha in self._linhas(self._chaves(span["persona"], span.get("modelo"), span.get("provedor"))):
            linha.custo_usd += float(span.get("custo_usd", 0.0))
            linha.tokens += int(span.get("tokens_in", 0)) + int(span.get("tokens_out", 0))
            linha.segundos += float(span.get("duracao_s", 0.0))

    def _da_tarefa(self, uuid: str, tarefa: str | None) -> dict[str, str]:
        """O modelo com que a persona trabalhou na tarefa (o do último turno dela ali), ou o atual."""
        modelo, provedor = self._ultimo_modelo.get((uuid, tarefa or ""), ("", ""))
        return self._chaves(uuid, modelo or None, provedor or None)

    def _somar_evento(self, ev: dict[str, Any]) -> None:
        acao, executor, por = ev.get("acao"), ev.get("responsavel"), ev.get("por")
        if ev["tipo"] == "tarefa" and acao in ("integrada", "devolvida") and executor:
            for linha in self._linhas(self._da_tarefa(executor, ev.get("tarefa"))):
                if acao == "integrada":
                    linha.concluidas += 1
                else:
                    linha.devolucoes += 1
            if por and por in self.personas:
                self._decisao(por, aprovou=acao == "integrada")
        elif ev["tipo"] == "revisao" and ev.get("revisor"):
            self._decisao(ev["revisor"], aprovou=ev.get("decisao") == "aprovar")

    def _decisao(self, revisor: str, aprovou: bool) -> None:
        for linha in self._linhas(self._chaves(revisor)):
            linha.decisoes += 1
            linha.aprovacoes += int(aprovou)


def _depois(registro: dict[str, Any], desde: datetime | None) -> bool:
    return desde is None or datetime.fromisoformat(registro["em"]) >= desde


def tabela(linhas: list[dict[str, Any]], titulo: str) -> str:
    """Texto para a CLI e o MCP: uma linha por chave, com os números que importam."""

    def f(valor: float | None, formato: str) -> str:
        return "—" if valor is None else format(valor, formato)

    saida = [
        f"## Por {titulo}",
        f"{'':<22}{'concl.':>7}{'devol.':>7}{'aprov.':>9}{'custo US$':>11}"
        f"{'US$/tarefa':>11}{'min/tarefa':>11}{'tokens':>10}",
    ]
    for x in linhas:
        aprov = f"{x['aprovacoes']}/{x['decisoes']}" if x["decisoes"] else "—"
        saida.append(
            f"{x['chave'][:21]:<22}{x['concluidas']:>7}{x['devolucoes']:>7}{aprov:>9}{x['custo_usd']:>11.4f}"
            f"{f(x['custo_por_tarefa'], '.4f'):>11}{f(x['minutos_por_tarefa'], '.1f'):>11}{x['tokens']:>10}"
        )
    return "\n".join(saida)


def relatorio(metricas: dict[str, list[dict[str, Any]]]) -> str:
    return "\n\n".join(tabela(metricas[a], a) for a in AGRUPAMENTOS)
