"""Quadro de tarefas: todas as tarefas das specs abertas, por status, com tempo na coluna e o que está parado.

`montar_quadro` é pura (recebe tudo, inclusive `agora`); `ler_quadro` lê os arquivos da fábrica e a chama.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from dark_factory.domain.models import Fabrica, Persona, Spec, StatusSpec, StatusTarefa, Tarefa
from dark_factory.orchestrator.session_state import EstadoSessoes
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo, ultimo_turno_por_persona

FECHADAS = frozenset({StatusSpec.MERGEADA, StatusSpec.ARQUIVADA})
ORDEM = (StatusTarefa.TODO, StatusTarefa.DOING, StatusTarefa.BLOCK, StatusTarefa.DONE)
ROTULOS = {
    StatusTarefa.TODO: "A fazer",
    StatusTarefa.DOING: "Em andamento",
    StatusTarefa.BLOCK: "Bloqueada",
    StatusTarefa.DONE: "Feita",
}


@dataclass(frozen=True, slots=True)
class Limites:
    """Quando um cartão vira "parado": derivado dos limites que a fábrica já tem, sem configuração nova."""

    andamento_s: float
    bloqueada_s: float | None

    @classmethod
    def da_fabrica(cls, f: Fabrica) -> Limites:
        bloqueada = f.ociosidade_max_h * 3600 if f.ociosidade_max_h is not None else None
        return cls(4 * f.timeout_turno_s, bloqueada)


@dataclass(frozen=True, slots=True)
class Cartao:
    spec: str
    tarefa: str
    titulo: str
    status: StatusTarefa
    responsavel: Persona | None
    sistema: str | None
    desde: datetime | None
    gate_rodando: str | None
    bloqueio: str | None
    aguardando_revisao: bool
    persona_travada: bool
    motivo_parada: str | None

    @property
    def parada(self) -> bool:
        return self.motivo_parada is not None

    def como_dict(self) -> dict[str, Any]:
        r = self.responsavel
        return {
            "spec": self.spec,
            "tarefa": self.tarefa,
            "titulo": self.titulo,
            "status": self.status.value,
            "responsavel": (
                {"uuid": r.uuid, "nome": r.nome, "provedor": r.provedor.value, "modelo": r.modelo} if r else None
            ),
            "sistema": self.sistema,
            "desde": self.desde.isoformat() if self.desde else None,
            "gate_rodando": self.gate_rodando,
            "bloqueio": self.bloqueio,
            "aguardando_revisao": self.aguardando_revisao,
            "persona_travada": self.persona_travada,
            "parada": self.parada,
            "motivo_parada": self.motivo_parada,
        }


@dataclass(frozen=True, slots=True)
class Quadro:
    gerado_em: datetime
    limites: Limites
    specs: tuple[Spec, ...]
    colunas: tuple[tuple[StatusTarefa, tuple[Cartao, ...]], ...]

    def cartoes(self, status: StatusTarefa) -> tuple[Cartao, ...]:
        return next(c for s, c in self.colunas if s == status)

    def como_dict(self) -> dict[str, Any]:
        return {
            "gerado_em": self.gerado_em.isoformat(),
            "limites": {"andamento_s": self.limites.andamento_s, "bloqueada_s": self.limites.bloqueada_s},
            "specs": [{"id": s.id, "titulo": s.titulo, "status": s.status.value} for s in self.specs],
            "colunas": [
                {"status": st.value, "rotulo": ROTULOS[st], "cartoes": [c.como_dict() for c in cartoes]}
                for st, cartoes in self.colunas
            ],
        }


@dataclass(frozen=True, slots=True)
class EntradaQuadro:
    specs: Sequence[Spec]
    tarefas: Mapping[str, Sequence[Tarefa]]
    eventos: Mapping[str, Sequence[dict[str, Any]]]
    """Eventos da linha do tempo por spec, em ordem."""
    personas: Mapping[str, Persona]
    gates_em_curso: Mapping[tuple[str, str], str]
    travadas: frozenset[str]
    limites: Limites
    atividade: Mapping[str, datetime] = field(default_factory=dict)
    """Última atividade de cada persona: fim do último turno, ou agora para quem está no meio de um turno."""


def montar_quadro(entrada: EntradaQuadro, agora: datetime) -> Quadro:
    abertas = tuple(s for s in entrada.specs if s.status not in FECHADAS)
    cartoes = [_cartao(entrada, t, agora) for s in abertas for t in entrada.tarefas.get(s.id, ())]
    colunas = tuple((st, tuple(sorted((c for c in cartoes if c.status == st), key=_ordem_na_coluna))) for st in ORDEM)
    return Quadro(agora, entrada.limites, abertas, colunas)


def _ordem_na_coluna(c: Cartao) -> tuple[bool, float]:
    """Parados primeiro; depois os que estão há mais tempo na coluna (sem `desde`, no fim)."""
    return (not c.parada, c.desde.timestamp() if c.desde else float("inf"))


def _desde(eventos: Sequence[dict[str, Any]], t: Tarefa) -> datetime | None:
    """Quando a tarefa entrou no status atual: o primeiro evento da última sequência com esse status."""
    desde: datetime | None = None
    for ev in eventos:
        if ev.get("tipo") != "tarefa" or ev.get("tarefa") != t.id or not ev.get("status"):
            continue
        if ev["status"] != t.status.value:
            desde = None
        elif desde is None:
            desde = datetime.fromisoformat(ev["em"])
    return desde


def _ultima_atividade(
    eventos: Sequence[dict[str, Any]], t: Tarefa, atividade: Mapping[str, datetime]
) -> datetime | None:
    """A última vez que algo aconteceu com a tarefa: um evento dela (devolução, gate, revisão...) ou um turno da
    persona dona. Quem trabalha muito tempo sem reportar não aparece como parado."""
    ems = [datetime.fromisoformat(ev["em"]) for ev in eventos if ev.get("tarefa") == t.id]
    if t.responsavel and t.responsavel in atividade:
        ems.append(atividade[t.responsavel])
    return max(ems, default=None)


def _cartao(entrada: EntradaQuadro, t: Tarefa, agora: datetime) -> Cartao:
    eventos = entrada.eventos.get(t.spec, ())
    desde = _desde(eventos, t)
    travada = t.status == StatusTarefa.DOING and t.responsavel in entrada.travadas
    gate = entrada.gates_em_curso.get((t.spec.upper(), t.id))
    ultima = agora if gate else _ultima_atividade(eventos, t, entrada.atividade)
    return Cartao(
        spec=t.spec,
        tarefa=t.id,
        titulo=t.titulo,
        status=t.status,
        responsavel=entrada.personas.get(t.responsavel) if t.responsavel else None,
        sistema=t.sistema,
        desde=desde,
        gate_rodando=gate,
        bloqueio=t.bloqueio,
        aguardando_revisao=t.aguardando_revisao,
        persona_travada=travada,
        motivo_parada=_motivo_parada(t.status, ultima, agora, entrada.limites, travada),
    )


def _motivo_parada(
    status: StatusTarefa, ultimo: datetime | None, agora: datetime, limites: Limites, travada: bool
) -> str | None:
    if status == StatusTarefa.DONE or status == StatusTarefa.TODO:
        return None
    if travada:
        return "persona travada"
    limite = limites.andamento_s if status == StatusTarefa.DOING else limites.bloqueada_s
    if ultimo is None or limite is None:
        return None
    parado = (agora - ultimo).total_seconds()
    return f"sem atividade há {duracao(parado)}" if parado > limite else None


def duracao(segundos: float) -> str:
    minutos = int(segundos // 60)
    if minutos < 60:
        return f"{minutos} min"
    horas, resto = divmod(minutos, 60)
    if horas < 24:
        return f"{horas} h" + (f" {resto} min" if resto else "")
    return f"{horas // 24} d {horas % 24} h"


def _em_ordem(eventos: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(eventos, key=lambda e: datetime.fromisoformat(e["em"]))


def _atividade(store: FactoryStore, em_turno: Collection[str], agora: datetime) -> dict[str, datetime]:
    return {**ultimo_turno_por_persona(store.runtime), **dict.fromkeys(em_turno, agora)}


def cartao_da_tarefa(
    store: FactoryStore,
    gates_em_curso: Mapping[tuple[str, str], str],
    t: Tarefa,
    agora: datetime,
    em_turno: Collection[str] = (),
) -> Cartao:
    """O cartão de uma tarefa, de spec aberta ou não (a gaveta abre também tarefas de specs já mergeadas)."""
    entrada = EntradaQuadro(
        specs=(),
        tarefas={},
        eventos={t.spec: _em_ordem(LinhaDoTempo(store.runtime).da_spec(t.spec))},
        personas={p.uuid: p for p in store.listar_personas()},
        gates_em_curso=gates_em_curso,
        travadas=frozenset(EstadoSessoes(store.runtime).travadas()),
        limites=Limites.da_fabrica(store.carregar_fabrica()),
        atividade=_atividade(store, em_turno, agora),
    )
    return _cartao(entrada, t, agora)


def ler_quadro(
    store: FactoryStore,
    gates_em_curso: Mapping[tuple[str, str], str],
    agora: datetime,
    em_turno: Collection[str] = (),
) -> Quadro:
    """`em_turno`: personas no meio de um turno agora (só o serve sabe); contam como ativas."""
    specs = store.listar_specs()
    abertas = [s for s in specs if s.status not in FECHADAS]
    linha = LinhaDoTempo(store.runtime)
    entrada = EntradaQuadro(
        specs=specs,
        tarefas={s.id: store.listar_tarefas(s.id) for s in abertas},
        eventos={s.id: _em_ordem(linha.da_spec(s.id)) for s in abertas},
        personas={p.uuid: p for p in store.listar_personas()},
        gates_em_curso=gates_em_curso,
        travadas=frozenset(EstadoSessoes(store.runtime).travadas()),
        limites=Limites.da_fabrica(store.carregar_fabrica()),
        atividade=_atividade(store, em_turno, agora),
    )
    return montar_quadro(entrada, agora)


def texto_do_quadro(q: Mapping[str, Any], so_andamento: bool = False) -> str:
    """O quadro em texto, a partir da forma JSON (`Quadro.como_dict` ou `GET /api/quadro`): a CLI usa a do serve
    quando ele está no ar, e assim ganha os gates em curso."""
    if not q["specs"]:
        return "Quadro vazio: nenhuma spec aberta."
    total = sum(len(c["cartoes"]) for c in q["colunas"])
    agora = datetime.fromisoformat(q["gerado_em"])
    linhas = [f"Quadro · {len(q['specs'])} specs abertas · {total} tarefas"]
    for col in q["colunas"]:
        if so_andamento and col["status"] != StatusTarefa.DOING.value:
            continue
        linhas.append(f"\n{col['rotulo']} ({len(col['cartoes'])})")
        linhas.extend(f"  {_linha_do_cartao(c, agora)}" for c in col["cartoes"])
    return "\n".join(linhas)


def _linha_do_cartao(c: Mapping[str, Any], agora: datetime) -> str:
    r = c["responsavel"]
    quem = f"{r['nome']} ({r['provedor']})" if r else "sem responsável"
    partes = [f"{c['spec']}/{c['tarefa']} {c['titulo']}", quem]
    if c["desde"]:
        partes.append(f"há {duracao((agora - datetime.fromisoformat(c['desde'])).total_seconds())}")
    if c["sistema"]:
        partes.append(f"sistema: {c['sistema']}")
    if c["gate_rodando"]:
        partes.append(f"gate rodando ({c['gate_rodando']})")
    if c["bloqueio"]:
        partes.append(f"bloqueio: {c['bloqueio']}")
    if c["motivo_parada"]:
        partes.append(f"PARADA: {c['motivo_parada']}")
    return " · ".join(partes)
