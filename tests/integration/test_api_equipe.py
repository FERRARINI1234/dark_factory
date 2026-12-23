"""API da aba Equipe: o que o formulário de persona precisa e a desativação pela UI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace

import httpx
import pytest

from dark_factory.api.app import criar_app
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.pricing import modelos_sugeridos
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena, eco

Cliente = tuple[httpx.AsyncClient, Orquestrador]


@pytest.fixture
async def cliente(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> AsyncIterator[Cliente]:
    store = fabrica_clonada
    store.salvar_fabrica(
        replace(store.carregar_fabrica(), skills_disponiveis=("python", "tdd"), mcps_disponiveis={"context7": {}})
    )
    store.commit("config: catálogo")
    orq = montar_cena(store, padrao=eco).orq
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        yield c, orq


async def test_fabrica_entrega_catalogos_e_modelos_para_o_formulario(cliente: Cliente) -> None:
    c, _ = cliente
    f = (await c.get("/api/fabrica")).json()
    assert f["skills_disponiveis"] == ["python", "tdd"] and f["mcps_disponiveis"] == ["context7"]
    assert "claude-haiku-5-5" in f["modelos_sugeridos"]["claude"]
    assert f["modelos_sugeridos"]["cursor"] == ["composer-2.5"]


def test_modelos_sugeridos_incluem_os_precos_da_fabrica() -> None:
    sugeridos = modelos_sugeridos({"gpt-x": {}, "claude-novo": {}})
    assert "gpt-x" in sugeridos["cursor"] and "claude-novo" in sugeridos["claude"]


async def test_formulario_cria_com_limite_de_subordinados(cliente: Cliente) -> None:
    c, orq = cliente
    r = await c.post(
        "/api/personas",
        json={
            "nome": "Lia",
            "funcao": "QA",
            "provedor": "cursor",
            "modelo": "composer-2.5",
            "agente_base": "python-developer",
            "superior": orq.store.carregar_fabrica().supervisor,
            "skills": ["tdd"],
            "pode_criar_personas": True,
            "max_subordinados": 3,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["max_subordinados"] == 3 and r.json()["skills"] == ["tdd"]


async def test_desativar_pela_ui_encerra_a_sessao_e_reativar_volta(cliente: Cliente) -> None:
    c, orq = cliente
    encerradas: list[str] = []

    async def encerrar(uuid: str) -> None:
        encerradas.append(uuid)

    orq.supervisor.encerrar = encerrar  # type: ignore[method-assign]
    r = await c.patch(f"/api/personas/{DIEGO}", json={"ativo": False})
    assert r.status_code == 200 and r.json()["ativo"] is False
    assert encerradas == [DIEGO]
    r = await c.patch(f"/api/personas/{DIEGO}", json={"ativo": True})
    assert r.json()["ativo"] is True and encerradas == [DIEGO]


async def test_ui_tem_formulario_completo_na_aba_equipe(cliente: Cliente) -> None:
    c, _ = cliente
    js = (await c.get("/js/app.js")).text
    for trecho in ('id="eq-nova"', "data-editar", "data-ativo", 'id="e-max"', "modelos_sugeridos", "campoLista"):
        assert trecho in js, trecho
