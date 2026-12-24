"""Notificações: o payload de cada formatador chega a um servidor HTTP local; destino com falha só gera log."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import Destino, Fabrica
from dark_factory.notify.notificador import Notificador
from dark_factory.orchestrator.events import EventBus, Evento
from dark_factory.store.codec import fabrica_de_meta
from dark_factory.store.factory_store import FactoryStore
from tests.support.servidor import servidor_no_ar

TIPOS = ("slack", "discord", "teams", "ntfy", "webhook")


class Receptor:
    def __init__(self) -> None:
        self.recebidos: dict[str, dict[str, Any]] = {}

    async def receber(self, request: Request) -> Response:
        tipo = request.path_params["tipo"]
        if tipo == "quebrado":
            return Response(status_code=500)
        corpo = await request.body()
        self.recebidos[tipo] = {"params": dict(request.query_params), "corpo": corpo.decode()}
        return Response("ok")

    def app(self) -> Starlette:
        return Starlette(routes=[Route("/{tipo}", self.receber, methods=["POST"])])


def _notificador(destinos: tuple[Destino, ...], teto: float | None = None) -> tuple[Notificador, EventBus, list[float]]:
    eventos, custo = EventBus(), [0.0]
    fabrica = Fabrica(raiz=Path("/x"), nome="Alfa", repo_alvo="r", notificacoes=destinos, teto_gasto_usd=teto)
    n = Notificador(lambda: fabrica, eventos, lambda: custo[0], lambda: {"u1": "Diego"})
    eventos.ouvir(n.ouvir)
    return n, eventos, custo


async def test_cada_formatador_entrega_o_payload_certo(monkeypatch: pytest.MonkeyPatch) -> None:
    receptor = Receptor()
    async with servidor_no_ar(receptor.app()) as raiz:
        for t in TIPOS:
            monkeypatch.setenv(f"DF_TESTE_{t.upper()}", f"{raiz}/{t}")
        n, eventos, _ = _notificador(tuple(Destino(t, f"DF_TESTE_{t.upper()}") for t in TIPOS))
        eventos.publicar("spec", spec="SPEC-001", status="pr_aberto", pr="https://h/pr/7")
        await n.concluir_envios()

    r = receptor.recebidos
    assert json.loads(r["slack"]["corpo"]) == {"text": "*[Alfa] PR aberto: SPEC-001*\nhttps://h/pr/7"}
    assert json.loads(r["discord"]["corpo"]) == {"content": "**[Alfa] PR aberto: SPEC-001**\nhttps://h/pr/7"}
    cartao = json.loads(r["teams"]["corpo"])["attachments"][0]
    assert cartao["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert [b["text"] for b in cartao["content"]["body"]] == ["[Alfa] PR aberto: SPEC-001", "https://h/pr/7"]
    assert r["ntfy"] == {
        "params": {"title": "[Alfa] PR aberto: SPEC-001", "tags": "pr_aberto"},
        "corpo": "https://h/pr/7",
    }
    webhook = json.loads(r["webhook"]["corpo"])
    assert webhook["evento"] == "pr_aberto" and webhook["dados"] == {"spec": "SPEC-001"}


async def test_destino_com_falha_so_gera_log(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    receptor = Receptor()
    async with servidor_no_ar(receptor.app()) as raiz:
        monkeypatch.setenv("DF_QUEBRADO", f"{raiz}/quebrado")
        monkeypatch.setenv("DF_BOM", f"{raiz}/webhook")
        monkeypatch.delenv("DF_SEM_URL", raising=False)
        destinos = (Destino("slack", "DF_QUEBRADO"), Destino("slack", "DF_SEM_URL"), Destino("webhook", "DF_BOM"))
        n, eventos, _ = _notificador(destinos)
        with caplog.at_level(logging.WARNING):
            eventos.publicar("spec", spec="SPEC-002", status="mergeada", pr="p")
            await n.concluir_envios()
    assert "webhook" in receptor.recebidos
    assert "HTTP 500" in caplog.text and "DF_SEM_URL não definida" in caplog.text


def _avisos(teto: float | None = None) -> tuple[Any, list[float], EventBus]:
    """`aviso(tipo, **dados)`: o nome do aviso que o evento gera, ou None."""
    n, eventos, custo = _notificador((), teto=teto)

    def aviso(tipo: str, **dados: Any) -> str | None:
        a = n.classificar(Evento(tipo, dados))
        return a.evento if a else None

    return aviso, custo, eventos


def test_persona_travada_vira_aviso() -> None:
    aviso, _, _ = _avisos()
    assert aviso("persona", persona="u1", status="travada", motivo="sem resposta") == "persona_travada"


def test_gate_avisa_so_na_terceira_falha_seguida() -> None:
    aviso, _, _ = _avisos()
    gate = {"spec": "S", "tarefa": "T-01", "log": "l"}
    assert [aviso("gate", ok=False, **gate) for _ in range(2)] == [None, None]
    assert aviso("gate", ok=True, **gate) is None  # um gate verde zera a contagem
    assert [aviso("gate", ok=False, **gate) for _ in range(3)] == [None, None, "gate_falhou_3x"]


def test_teto_avisa_uma_vez_aos_80_e_uma_vez_aos_100() -> None:
    aviso, custo, _ = _avisos(teto=10.0)
    custo[0] = 7.0
    assert aviso("persona", persona="u1", custo_usd=0.1) is None
    custo[0] = 8.5
    assert [aviso("persona", persona="u1", custo_usd=0.1) for _ in range(2)] == ["teto_80", None]
    custo[0] = 10.0
    assert [aviso("persona", persona="u1", custo_usd=0.1) for _ in range(2)] == ["teto_100", None]


def test_so_spec_aguardando_o_dono_vira_aviso() -> None:
    aviso, _, _ = _avisos()
    assert aviso("spec", spec="S", status="aguardando_dono") == "spec_aguardando_dono"
    assert aviso("spec", spec="S", status="em_revisao") is None


def test_aviso_chega_ao_navegador_com_o_nome_da_persona() -> None:
    _, _, eventos = _avisos()
    no_navegador: list[Evento] = []
    eventos.ouvir(lambda ev: no_navegador.append(ev) if ev.tipo == "notificacao" else None)
    eventos.publicar("persona", persona="u1", status="travada", motivo="x")
    assert no_navegador[-1].dados["titulo"] == "Diego travou"


def test_destino_invalido_no_factory_md() -> None:
    with pytest.raises(ValueError, match="cada destino precisa de tipo"):
        fabrica_de_meta(
            Path("/x"), {"nome": "a", "repo_alvo": "r", "notificacoes": [{"tipo": "email", "url_env": "X"}]}
        )


async def test_notificar_teste_pela_cli(fabrica: FactoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    fabrica.salvar_fabrica(
        replace(fabrica.carregar_fabrica(), notificacoes=(Destino("webhook", "DF_CLI"), Destino("slack", "DF_NADA")))
    )
    fabrica.commit("notificacoes")
    monkeypatch.delenv("DF_NADA", raising=False)
    receptor = Receptor()
    async with servidor_no_ar(receptor.app()) as raiz:
        monkeypatch.setenv("DF_CLI", f"{raiz}/webhook")
        r = await _invocar(["notificar-teste", "-f", str(fabrica.raiz)])
    assert r.exit_code == 1
    assert "✓ webhook (DF_CLI)" in r.output and "✗ slack (DF_NADA): variável DF_NADA não definida" in r.output
    assert json.loads(receptor.recebidos["webhook"]["corpo"])["evento"] == "teste"


async def _invocar(args: list[str]) -> Any:
    """A CLI roda asyncio.run: chamada numa thread para não colidir com o loop do teste (e do servidor)."""
    import asyncio

    return await asyncio.to_thread(CliRunner().invoke, app, args)
