from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
from mcp import Client

from dark_factory.api.app import com_mcp, criar_app
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, SOFIA
from tests.support.orquestracao import Cena, MontarCena, eco
from tests.support.servidor import servidor_no_ar


@pytest.fixture
def cena(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> Cena:
    """Orquestrador em que toda persona responde "<nome> recebeu"."""
    return montar_cena(fabrica_clonada, padrao=eco)


@pytest.fixture
async def cliente(cena: Cena) -> AsyncIterator[tuple[httpx.AsyncClient, Cena]]:
    app = criar_app(cena.orq)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, cena


async def test_fabrica_personas_e_edicao(cliente: tuple[httpx.AsyncClient, Cena]) -> None:
    c, _ = cliente
    assert (await c.get("/api/fabrica")).json()["supervisor"] == SOFIA
    nomes = {p["nome"] for p in (await c.get("/api/personas")).json()}
    assert nomes == {"Sofia", "Diego", "Otto"}
    r = await c.post(
        "/api/personas",
        json={
            "nome": "Lia",
            "funcao": "QA",
            "provedor": "claude",
            "modelo": "claude-haiku-5-5",
            "agente_base": "python-developer",
            "superior": SOFIA,
        },
    )
    assert r.status_code == 201, r.text
    lia = r.json()["uuid"]
    r = await c.patch(f"/api/personas/{lia}", json={"janela_contexto_max": 60000, "skills": ["pytest"]})
    assert r.json()["janela_contexto_max"] == 60000
    detalhe = (await c.get(f"/api/personas/{lia}")).json()
    assert "PERSONA.md" in detalhe["arquivos"]
    assert (await c.post("/api/personas", json={"nome": "X"})).status_code == 422


async def test_agentes_ver_editar_duplicar(cliente: tuple[httpx.AsyncClient, Cena]) -> None:
    c, _ = cliente
    lista = (await c.get("/api/agentes")).json()
    assert lista[0]["nome"] == "python-developer" and set(lista[0]["usado_por"]) == {"Sofia", "Diego", "Otto"}
    texto = (await c.get("/api/agentes/python-developer")).json()["texto"]
    r = await c.put("/api/agentes/python-developer", json={"texto": texto.replace("Escreva testes.", "Use TDD.")})
    assert r.status_code == 200
    assert "Use TDD." in (await c.get("/api/agentes/python-developer")).json()["texto"]
    r = await c.post("/api/agentes/python-developer/duplicar", json={"sufixo": "Diego"})
    assert r.json()["nome"] == "python-developer-diego"


async def test_demanda_chega_ao_supervisor_e_chat(cliente: tuple[httpx.AsyncClient, Cena]) -> None:
    c, cena = cliente
    r = await c.post("/api/demandas", json={"titulo": "Parser", "texto": "ler YAML"})
    assert r.status_code == 201 and r.json()["entregues"] == 1
    await cena.esperar_quieto()
    conversa = (await c.get(f"/api/personas/{SOFIA}/chat")).json()
    assert "Demanda nova" in conversa[0]["texto"] and conversa[-1]["texto"] == "Sofia recebeu"
    await c.post(f"/api/personas/{DIEGO}/chat", json={"texto": "oi Diego"})
    await cena.esperar_quieto()
    assert (await c.get(f"/api/personas/{DIEGO}/chat")).json()[-1]["texto"] == "Diego recebeu"


async def test_arquivos_e_specs(cliente: tuple[httpx.AsyncClient, Cena]) -> None:
    c, _ = cliente
    nomes = {i["nome"] for i in (await c.get("/api/arquivos")).json()}
    assert {"personas", "specs", "agentes", "FACTORY.md"} <= nomes and "repo" not in nomes
    assert "nome:" in (await c.get("/api/arquivo", params={"caminho": "FACTORY.md"})).json()["conteudo"]
    assert (await c.get("/api/arquivo", params={"caminho": "../../etc/passwd"})).status_code == 400
    assert (await c.get("/api/specs")).json() == []


async def test_servidor_unico_api_mcp_e_sse(cena: Cena) -> None:
    orq = cena.orq
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens))
    async with servidor_no_ar(asgi) as base:
        async with Client(f"{base}/mcp/{orq.tokens.emitir(SOFIA)}") as mcp:
            r = await mcp.call_tool("ver_minha_equipe", {})
            assert not r.is_error
        async with httpx.AsyncClient(base_url=base, timeout=5) as c, c.stream("GET", "/api/events") as fluxo:
            # O SSE só recebe o que é publicado depois de assinar; espera a assinatura existir.
            await cena.ate(lambda: bool(orq.eventos._assinantes))
            await c.post("/api/pausar")
            async with asyncio.timeout(5):
                async for linha in fluxo.aiter_lines():
                    if linha.startswith("data:"):
                        assert json.loads(linha[5:])["pausada"] is True
                        break


async def test_ui_servida_com_escape_e_specs_com_status(cena: Cena) -> None:
    orq, store = cena.orq, cena.orq.store
    app = criar_app(orq)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        html = (await c.get("/")).text
        assert "dark_factory" in html and "js/app.js" in html
        js = (await c.get("/js/app.js")).text
        assert "const esc" in js and "EventSource" in js
        assert (await c.get("/css/app.css")).status_code == 200
        f = orq.ferramentas
        sofia = store.obter_persona(SOFIA)
        f.criar_spec(sofia, "Parser", "d", "o", "p")
        f.criar_tarefa(sofia, "SPEC-001", "Ler", "d", "p", responsavel="Diego")
        spec = (await c.get("/api/specs")).json()[0]
        assert spec["tarefas"][0]["status"] == "todo"


async def test_retomar_persona_travada(cliente: tuple[httpx.AsyncClient, Cena]) -> None:
    c, cena = cliente
    orq = cena.orq
    orq.supervisor._marcar_travada(DIEGO, "teste")
    assert (await c.get(f"/api/personas/{DIEGO}")).json()["estado"]["status"] == "travada"
    r = await c.post(f"/api/personas/{DIEGO}/retomar")
    assert r.status_code == 202 and not orq.supervisor.travada(DIEGO)
    assert (await c.post("/api/personas/nao-existe/retomar")).status_code == 404
