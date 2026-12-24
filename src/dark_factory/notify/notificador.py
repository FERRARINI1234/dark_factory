"""Notificações: os eventos que pedem o dono viram um Aviso, enviado a cada destino por webhook e ao navegador.

O `Notificador` ouve o barramento. Envios são tarefas em segundo plano com timeout de 5 s: um destino lento ou
fora do ar só gera um log, nunca segura o orquestrador. O navegador recebe o mesmo aviso como evento
`notificacao` no SSE.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from dark_factory.domain.models import Destino, Fabrica
from dark_factory.orchestrator.events import EventBus, Evento

log = logging.getLogger(__name__)

EVENTOS = (
    "persona_travada",
    "gate_falhou_3x",
    "teto_80",
    "teto_100",
    "teto_spec",
    "spec_aguardando_dono",
    "pr_aberto",
    "spec_mergeada",
)
TIMEOUT_S = 5.0
FALHAS_DE_GATE = 3


@dataclass(frozen=True)
class Aviso:
    evento: str
    titulo: str
    texto: str
    dados: dict[str, Any] = field(default_factory=dict)


def _slack(a: Aviso) -> dict[str, Any]:
    return {"json": {"text": f"*{a.titulo}*\n{a.texto}"}}


def _discord(a: Aviso) -> dict[str, Any]:
    return {"json": {"content": f"**{a.titulo}**\n{a.texto}"}}


def _teams(a: Aviso) -> dict[str, Any]:
    cartao = {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {"type": "TextBlock", "text": a.titulo, "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": a.texto, "wrap": True},
        ],
    }
    return {
        "json": {
            "type": "message",
            "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": cartao}],
        }
    }


def _ntfy(a: Aviso) -> dict[str, Any]:
    return {"params": {"title": a.titulo, "tags": a.evento}, "content": a.texto.encode("utf-8")}


def _webhook(a: Aviso) -> dict[str, Any]:
    return {
        "json": {
            "evento": a.evento,
            "titulo": a.titulo,
            "texto": a.texto,
            "dados": a.dados,
            "em": datetime.now().astimezone().isoformat(),
        }
    }


FORMATADORES: dict[str, Callable[[Aviso], dict[str, Any]]] = {
    "slack": _slack,
    "discord": _discord,
    "teams": _teams,
    "ntfy": _ntfy,
    "webhook": _webhook,
}


async def enviar(destino: Destino, aviso: Aviso, cliente: httpx.AsyncClient | None = None) -> str | None:
    """Manda o aviso ao destino. Devolve None se deu certo, ou o motivo da falha."""
    url = os.environ.get(destino.url_env)
    if not url:
        return f"variável {destino.url_env} não definida"
    try:
        if cliente is None:
            async with httpx.AsyncClient(timeout=TIMEOUT_S) as novo:
                r = await novo.post(url, **FORMATADORES[destino.tipo](aviso))
        else:
            r = await cliente.post(url, **FORMATADORES[destino.tipo](aviso))
    except httpx.HTTPError as exc:
        return f"{type(exc).__name__}: {exc}"
    return None if r.is_success else f"HTTP {r.status_code}"


class Notificador:
    def __init__(
        self,
        fabrica: Callable[[], Fabrica],
        eventos: EventBus,
        custo_total: Callable[[], float],
        nomes: Callable[[], dict[str, str]],
    ) -> None:
        self.fabrica = fabrica
        self.eventos = eventos
        self.custo_total = custo_total
        self.nomes = nomes
        self._falhas_de_gate: defaultdict[tuple[str, str], int] = defaultdict(int)
        self._tetos_avisados: set[str] = set()
        self._envios: set[asyncio.Task[None]] = set()

    def ouvir(self, evento: Evento) -> None:
        aviso = self.classificar(evento)
        if aviso is None:
            return
        self.eventos.publicar("notificacao", evento=aviso.evento, titulo=aviso.titulo, texto=aviso.texto)
        fabrica = self.fabrica()
        aviso = Aviso(aviso.evento, f"[{fabrica.nome}] {aviso.titulo}", aviso.texto, aviso.dados)
        for destino in fabrica.notificacoes:
            if not destino.eventos or aviso.evento in destino.eventos:
                self._agendar(destino, aviso)

    def _agendar(self, destino: Destino, aviso: Aviso) -> None:
        try:
            tarefa = asyncio.get_running_loop().create_task(self._enviar(destino, aviso))
        except RuntimeError:
            return
        self._envios.add(tarefa)
        tarefa.add_done_callback(self._envios.discard)

    async def _enviar(self, destino: Destino, aviso: Aviso) -> None:
        if (falha := await enviar(destino, aviso)) is not None:
            log.warning("notificação %s para %s (%s) falhou: %s", aviso.evento, destino.tipo, destino.url_env, falha)

    async def concluir_envios(self) -> None:
        """Espera os envios em andamento (para testes e para o desligamento)."""
        if self._envios:
            await asyncio.gather(*self._envios, return_exceptions=True)

    def classificar(self, ev: Evento) -> Aviso | None:
        d = ev.dados
        if ev.tipo == "persona" and d.get("status") == "travada":
            nome = self.nomes().get(d["persona"], d["persona"])
            return Aviso(
                "persona_travada",
                f"{nome} travou",
                f"{d.get('motivo', '')}. Retome pela UI ou com dark-factory retomar.",
                {"persona": d["persona"]},
            )
        if ev.tipo == "gate" and d.get("tarefa"):
            return self._gate(d)
        if ev.tipo == "spec":
            return self._spec(d)
        if ev.tipo == "orcamento" and d.get("atingido"):
            return Aviso(
                "teto_spec",
                f"{d['spec']} atingiu o teto de gasto",
                f"US$ {d.get('custo_usd', 0):.2f} de US$ {d.get('teto_usd', 0):.2f}. A spec parou e aguarda você.",
                {"spec": d["spec"]},
            )
        if ev.tipo == "persona" and d.get("custo_usd") is not None:
            return self._teto()
        return None

    def _gate(self, d: dict[str, Any]) -> Aviso | None:
        chave = (d["spec"], d["tarefa"])
        if d.get("ok"):
            self._falhas_de_gate.pop(chave, None)
            return None
        self._falhas_de_gate[chave] += 1
        if self._falhas_de_gate[chave] != FALHAS_DE_GATE:
            return None
        return Aviso(
            "gate_falhou_3x",
            f"Gate falhou {FALHAS_DE_GATE} vezes em {d['spec']}/{d['tarefa']}",
            f"Log: {d.get('log', '')}",
            {"spec": d["spec"], "tarefa": d["tarefa"]},
        )

    def _spec(self, d: dict[str, Any]) -> Aviso | None:
        status, spec = d.get("status"), d.get("spec")
        if status == "pr_aberto":
            return Aviso("pr_aberto", f"PR aberto: {spec}", str(d.get("pr") or ""), {"spec": spec})
        if status == "mergeada":
            return Aviso("spec_mergeada", f"{spec} mergeada", str(d.get("pr") or ""), {"spec": spec})
        if status == "aguardando_dono":
            return Aviso(
                "spec_aguardando_dono",
                f"{spec} aguarda a sua aprovação",
                f"Aprove ou reprove pela UI ou com dark-factory aprovar {spec}.",
                {"spec": spec},
            )
        return None

    def _teto(self) -> Aviso | None:
        teto = self.fabrica().teto_gasto_usd
        if not teto:
            return None
        custo = self.custo_total()
        for marca, fracao in (("teto_100", 1.0), ("teto_80", 0.8)):
            if custo >= teto * fracao:
                if marca in self._tetos_avisados:
                    return None
                self._tetos_avisados.update({"teto_80", marca})
                texto = "A fábrica pausou." if marca == "teto_100" else "A fábrica pausa ao atingir o teto."
                return Aviso(
                    marca,
                    f"Gasto em {round(100 * custo / teto)}% do teto",
                    f"US$ {custo:.2f} de US$ {teto:.2f}. {texto}",
                    {"custo_usd": custo, "teto_usd": teto},
                )
        return None
