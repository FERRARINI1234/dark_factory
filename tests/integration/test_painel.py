"""Painel de várias fábricas: no ar (pela API do serve) e fora do ar (pelos arquivos), com o total somado."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from typer.testing import CliRunner

from dark_factory.admin.painel import criar_app_painel, resumo_do_conjunto, tabela
from dark_factory.cli import app
from dark_factory.domain.models import Spec, StatusSpec
from dark_factory.orchestrator.processos import RegistroServe
from dark_factory.store.factory_store import FactoryStore, agora
from tests.support.projetos import fabrica_quickstart
from tests.support.servidor import servidor_no_ar


@pytest.fixture(autouse=True)
def serves_falsos(monkeypatch: pytest.MonkeyPatch) -> None:
    """O processo do teste faz o papel do serve registrado (o painel confere que o pid é de um serve)."""
    monkeypatch.setattr("dark_factory.orchestrator.processos._e_um_serve", lambda _pid: True)


async def _fabrica(tmp_path: Path, nome: str) -> FactoryStore:
    return await fabrica_quickstart(tmp_path, nome)


def _porta_fechada() -> int:
    """Uma porta que o sistema acabou de liberar: ninguém escuta nela."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _spec(store: FactoryStore, titulo: str, status: StatusSpec, **campos: Any) -> str:
    spec_id = store.proximo_id_spec()
    store.salvar_spec(
        Spec(spec_id, titulo, status, None, None, agora(), FactoryStore.pasta_para_spec(spec_id, titulo), **campos)
    )
    return spec_id


def _api(pausada: bool, custo: float, personas: list[dict[str, Any]]) -> FastAPI:
    api = FastAPI()
    api.get("/api/fabrica")(
        lambda: {
            "pausada": pausada,
            "motivo": "teto" if pausada else None,
            "custo_total_usd": custo,
            "teto_gasto_usd": 20,
        }
    )
    api.get("/api/personas")(lambda: personas)
    return api


async def test_duas_no_ar_e_uma_fora_com_o_total_somado(tmp_path: Path) -> None:
    alfa, beta, gama = [await _fabrica(tmp_path, n) for n in ("Alfa", "Beta", "Gama")]
    aguardando = _spec(alfa, "Relatório", StatusSpec.AGUARDANDO_DONO)
    _spec(alfa, "Antiga", StatusSpec.ARQUIVADA)
    bloqueada = _spec(beta, "Cara", StatusSpec.EM_ANDAMENTO, bloqueada_orcamento=True)
    travada = [{"nome": "Ana", "estado": {"status": "travada"}}, {"nome": "Rui", "estado": {"status": "ocioso"}}]

    async with (
        servidor_no_ar(_api(False, 1.5, travada)) as url_alfa,
        servidor_no_ar(_api(True, 2.25, [])) as url_beta,
    ):
        RegistroServe(alfa.runtime).registrar(int(url_alfa.rsplit(":", 1)[1]))
        RegistroServe(beta.runtime).registrar(int(url_beta.rsplit(":", 1)[1]))
        conjunto = await asyncio.to_thread(resumo_do_conjunto, [alfa, beta, gama])

    por_nome = {f["nome"]: f for f in conjunto["fabricas"]}
    assert por_nome["Alfa"]["situacao"] == "no ar" and por_nome["Alfa"]["url"] == url_alfa
    assert por_nome["Alfa"]["aguardando_dono"] == [aguardando] and por_nome["Alfa"]["specs_abertas"] == 1
    assert por_nome["Alfa"]["travadas"] == ["Ana"]
    assert por_nome["Beta"]["situacao"] == "pausada" and por_nome["Beta"]["bloqueadas_orcamento"] == [bloqueada]
    assert por_nome["Gama"]["situacao"] == "parada" and por_nome["Gama"]["url"] is None
    assert conjunto["total"] == {"custo_usd": 3.75, "specs_abertas": 2, "aguardando_dono": 1, "travadas": 1, "no_ar": 2}
    texto = tabela(conjunto)
    assert f"aguardando dono: {aguardando}" in texto and "Total: 3 fábricas (2 no ar)" in texto


async def test_serve_registrado_que_nao_responde_aparece_sem_resposta(tmp_path: Path) -> None:
    alfa = await _fabrica(tmp_path, "Alfa")
    RegistroServe(alfa.runtime).registrar(_porta_fechada())
    conjunto = await asyncio.to_thread(resumo_do_conjunto, [alfa])
    assert conjunto["fabricas"][0]["situacao"] == "sem resposta"


async def test_serve_que_nao_responde_no_prazo_aparece_sem_resposta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alfa = await _fabrica(tmp_path, "Alfa")
    lento = FastAPI()

    @lento.get("/api/fabrica")
    async def demora() -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    monkeypatch.setattr("dark_factory.admin.painel.PRAZO_S", 0.1)
    async with servidor_no_ar(lento) as url:
        RegistroServe(alfa.runtime).registrar(int(url.rsplit(":", 1)[1]))
        conjunto = await asyncio.to_thread(resumo_do_conjunto, [alfa])
    assert conjunto["fabricas"][0]["situacao"] == "sem resposta"


async def test_pagina_e_api_do_painel(tmp_path: Path) -> None:
    await _fabrica(tmp_path, "Alfa")
    async with servidor_no_ar(criar_app_painel()) as url:
        import httpx

        async with httpx.AsyncClient() as c:
            pagina = (await c.get(url)).text
            dados = (await c.get(f"{url}/api/painel")).json()
    assert "painel das fábricas" in pagina
    assert [f["nome"] for f in dados["fabricas"]] == ["Alfa"]


async def test_status_sem_fabrica_com_varias_registradas_mostra_a_tabela(tmp_path: Path) -> None:
    for nome in ("Alfa", "Beta"):
        await _fabrica(tmp_path, nome)
    r = await asyncio.to_thread(CliRunner().invoke, app, ["status"])
    assert r.exit_code == 0 and "- Alfa · parada" in r.output and "Total: 2 fábricas (0 no ar)" in r.output
