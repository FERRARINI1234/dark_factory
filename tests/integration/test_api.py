from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import Client

from dark_factory.api.app import com_mcp, criar_app
from dark_factory.domain.models import Persona
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore
from tests.fakes import DIEGO, SOFIA, FluxoNulo, fabrica_com_equipe
from tests.integration.test_mcp_fabrica import _porta_livre
from tests.integration.test_orquestrador import esperar_quieto


def _orq(store: FactoryStore) -> Orquestrador:
    def criar(persona: Persona) -> FakeAdapter:
        async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
            return [AdapterEvent("texto", {"texto": f"{persona.nome} recebeu"})]

        return FakeAdapter(roteiro)

    return Orquestrador.montar(store, "http://127.0.0.1:1/mcp", criar, lambda _: FluxoNulo())


@pytest.fixture
async def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    await Worktrees(s.raiz).clonar(str(repo_remoto))
    return s


@pytest.fixture
async def cliente(store: FactoryStore) -> AsyncIterator[tuple[httpx.AsyncClient, Orquestrador]]:
    orq = _orq(store)
    app = criar_app(orq)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, orq
    await orq.parar()


async def test_fabrica_personas_e_edicao(cliente: tuple[httpx.AsyncClient, Orquestrador]) -> None:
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


async def test_agentes_ver_editar_duplicar(cliente: tuple[httpx.AsyncClient, Orquestrador]) -> None:
    c, _ = cliente
    lista = (await c.get("/api/agentes")).json()
    assert lista[0]["nome"] == "python-developer" and set(lista[0]["usado_por"]) == {"Sofia", "Diego", "Otto"}
    texto = (await c.get("/api/agentes/python-developer")).json()["texto"]
    r = await c.put("/api/agentes/python-developer", json={"texto": texto.replace("Escreva testes.", "Use TDD.")})
    assert r.status_code == 200
    assert "Use TDD." in (await c.get("/api/agentes/python-developer")).json()["texto"]
    r = await c.post("/api/agentes/python-developer/duplicar", json={"sufixo": "Diego"})
    assert r.json()["nome"] == "python-developer-diego"


async def test_demanda_chega_ao_supervisor_e_chat(cliente: tuple[httpx.AsyncClient, Orquestrador]) -> None:
    c, orq = cliente
    r = await c.post("/api/demandas", json={"titulo": "Parser", "texto": "ler YAML"})
    assert r.status_code == 201 and r.json()["entregues"] == 1
    await esperar_quieto(orq)
    conversa = (await c.get(f"/api/personas/{SOFIA}/chat")).json()
    assert "Demanda nova" in conversa[0]["texto"] and conversa[-1]["texto"] == "Sofia recebeu"
    await c.post(f"/api/personas/{DIEGO}/chat", json={"texto": "oi Diego"})
    await esperar_quieto(orq)
    assert (await c.get(f"/api/personas/{DIEGO}/chat")).json()[-1]["texto"] == "Diego recebeu"


async def test_arquivos_e_specs(cliente: tuple[httpx.AsyncClient, Orquestrador]) -> None:
    c, _ = cliente
    nomes = {i["nome"] for i in (await c.get("/api/arquivos")).json()}
    assert {"personas", "specs", "agentes", "FACTORY.md"} <= nomes and "repo" not in nomes
    assert "nome:" in (await c.get("/api/arquivo", params={"caminho": "FACTORY.md"})).json()["conteudo"]
    assert (await c.get("/api/arquivo", params={"caminho": "../../etc/passwd"})).status_code == 400
    assert (await c.get("/api/specs")).json() == []


async def test_servidor_unico_api_mcp_e_sse(store: FactoryStore) -> None:
    orq = _orq(store)
    porta = _porta_livre()
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens))
    servidor = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=porta, log_level="warning"))
    tarefa = asyncio.create_task(servidor.serve())
    while not servidor.started:
        await asyncio.sleep(0.02)
    base = f"http://127.0.0.1:{porta}"
    try:
        async with Client(f"{base}/mcp/{orq.tokens.emitir(SOFIA)}") as mcp:
            r = await mcp.call_tool("ver_minha_equipe", {})
            assert not r.is_error
        async with httpx.AsyncClient(base_url=base, timeout=5) as c, c.stream("GET", "/api/events") as fluxo:
            await asyncio.sleep(0.1)
            await c.post("/api/pausar")
            async for linha in fluxo.aiter_lines():
                if linha.startswith("data:"):
                    assert json.loads(linha[5:])["pausada"] is True
                    break
    finally:
        servidor.should_exit = True
        await tarefa


async def test_ui_servida_com_escape_e_specs_com_status(store: FactoryStore) -> None:
    orq = _orq(store)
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
    await orq.parar()


async def test_retomar_persona_travada(cliente: tuple[httpx.AsyncClient, Orquestrador]) -> None:
    c, orq = cliente
    orq.supervisor._marcar_travada(DIEGO, "teste")
    assert (await c.get(f"/api/personas/{DIEGO}")).json()["estado"]["status"] == "travada"
    r = await c.post(f"/api/personas/{DIEGO}/retomar")
    assert r.status_code == 202 and not orq.supervisor.travada(DIEGO)
    assert (await c.post("/api/personas/nao-existe/retomar")).status_code == 404
