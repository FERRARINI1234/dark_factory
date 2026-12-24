"""API HTTP da UI (`/api/...`), a própria UI estática e o servidor único que junta API, MCP e SSE.

Quase todos os testes usam o app ASGI em processo (`httpx.ASGITransport`); só os de servidor único sobem
um uvicorn de verdade.
"""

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

LIA = {
    "nome": "Lia",
    "funcao": "QA",
    "provedor": "claude",
    "modelo": "claude-haiku-5-5",
    "agente_base": "python-developer",
    "superior": SOFIA,
}


@pytest.fixture
def cena(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> Cena:
    """Orquestrador em que toda persona responde "<nome> recebeu"."""
    return montar_cena(fabrica_clonada, padrao=eco)


@pytest.fixture
async def api(cena: Cena) -> AsyncIterator[httpx.AsyncClient]:
    """Cliente HTTP falando com o app da `cena` em processo."""
    transporte = httpx.ASGITransport(app=criar_app(cena.orq))
    async with httpx.AsyncClient(transport=transporte, base_url="http://t") as c:
        yield c


# ---------- fábrica e personas ----------


async def test_fabrica_informa_a_supervisora(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/fabrica")).json()["supervisor"] == SOFIA


async def test_lista_as_personas_da_equipe(api: httpx.AsyncClient) -> None:
    assert {p["nome"] for p in (await api.get("/api/personas")).json()} == {"Sofia", "Diego", "Otto"}


async def test_cria_persona_edita_e_mostra_os_arquivos_dela(api: httpx.AsyncClient) -> None:
    r = await api.post("/api/personas", json=LIA)
    assert r.status_code == 201, r.text
    lia = r.json()["uuid"]
    r = await api.patch(f"/api/personas/{lia}", json={"janela_contexto_max": 60000, "skills": ["pytest"]})
    assert r.json()["janela_contexto_max"] == 60000
    assert "PERSONA.md" in (await api.get(f"/api/personas/{lia}")).json()["arquivos"]


async def test_criar_persona_sem_os_campos_obrigatorios_e_422(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/personas", json={"nome": "X"})).status_code == 422


async def test_retomar_persona_travada_destrava(api: httpx.AsyncClient, cena: Cena) -> None:
    cena.orq.supervisor._marcar_travada(DIEGO, "teste")
    assert (await api.get(f"/api/personas/{DIEGO}")).json()["estado"]["status"] == "travada"
    r = await api.post(f"/api/personas/{DIEGO}/retomar")
    assert r.status_code == 202 and not cena.orq.supervisor.travada(DIEGO)


async def test_retomar_persona_inexistente_e_404(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/personas/nao-existe/retomar")).status_code == 404


# ---------- agentes ----------


async def test_lista_agentes_com_as_personas_que_usam_cada_um(api: httpx.AsyncClient) -> None:
    por_nome = {a["nome"]: a for a in (await api.get("/api/agentes")).json()}
    assert set(por_nome["python-developer"]["usado_por"]) == {"Sofia", "Diego", "Otto"}
    assert por_nome["bibliotecaria"]["usado_por"] == []


async def test_editar_o_texto_do_agente_persiste(api: httpx.AsyncClient) -> None:
    texto = (await api.get("/api/agentes/python-developer")).json()["texto"]
    r = await api.put("/api/agentes/python-developer", json={"texto": texto.replace("Escreva testes.", "Use TDD.")})
    assert r.status_code == 200
    assert "Use TDD." in (await api.get("/api/agentes/python-developer")).json()["texto"]


async def test_duplicar_agente_cria_copia_com_o_sufixo(api: httpx.AsyncClient) -> None:
    r = await api.post("/api/agentes/python-developer/duplicar", json={"sufixo": "Diego"})
    assert r.json()["nome"] == "python-developer-diego"


# ---------- demandas e chat ----------


async def test_demanda_chega_a_supervisora_e_aparece_no_chat_dela(api: httpx.AsyncClient, cena: Cena) -> None:
    r = await api.post("/api/demandas", json={"titulo": "Parser", "texto": "ler YAML"})
    assert r.status_code == 201 and r.json()["entregues"] == 1
    await cena.esperar_quieto()
    conversa = (await api.get(f"/api/personas/{SOFIA}/chat")).json()
    assert "Demanda nova" in conversa[0]["texto"] and conversa[-1]["texto"] == "Sofia recebeu"


async def test_mensagem_no_chat_acorda_a_persona_e_a_resposta_aparece(api: httpx.AsyncClient, cena: Cena) -> None:
    await api.post(f"/api/personas/{DIEGO}/chat", json={"texto": "oi Diego"})
    await cena.esperar_quieto()
    assert (await api.get(f"/api/personas/{DIEGO}/chat")).json()[-1]["texto"] == "Diego recebeu"


# ---------- arquivos e specs ----------


async def test_arvore_de_arquivos_mostra_o_estado_e_esconde_o_clone(api: httpx.AsyncClient) -> None:
    nomes = {i["nome"] for i in (await api.get("/api/arquivos")).json()}
    assert {"personas", "specs", "agentes", "FACTORY.md"} <= nomes and "repo" not in nomes


async def test_le_arquivo_da_fabrica(api: httpx.AsyncClient) -> None:
    assert "nome:" in (await api.get("/api/arquivo", params={"caminho": "FACTORY.md"})).json()["conteudo"]


async def test_caminho_fora_da_fabrica_e_recusado(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/arquivo", params={"caminho": "../../etc/passwd"})).status_code == 400


async def test_specs_comeca_vazia(api: httpx.AsyncClient) -> None:
    assert (await api.get("/api/specs")).json() == []


async def test_specs_trazem_o_status_de_cada_tarefa(api: httpx.AsyncClient, cena: Cena) -> None:
    f, sofia = cena.orq.ferramentas, cena.orq.store.obter_persona(SOFIA)
    f.criar_spec(sofia, "Parser", "d", "o", "p")
    f.criar_tarefa(sofia, "SPEC-001", "Ler", "d", "p", responsavel="Diego")
    assert (await api.get("/api/specs")).json()[0]["tarefas"][0]["status"] == "todo"


# ---------- UI ----------


async def test_ui_e_seus_assets_sao_servidos(api: httpx.AsyncClient) -> None:
    html = (await api.get("/")).text
    assert "dark_factory" in html and "js/app.js" in html
    assert (await api.get("/css/app.css")).status_code == 200


async def test_js_da_ui_escapa_html_e_assina_o_sse(api: httpx.AsyncClient) -> None:
    """`esc` protege a UI de conteúdo vindo das personas; `EventSource` mantém a tela ao vivo."""
    js = (await api.get("/js/app.js")).text
    assert "const esc" in js and "EventSource" in js


# ---------- servidor único (uvicorn de verdade) ----------


async def test_servidor_unico_atende_o_mcp_das_personas(cena: Cena) -> None:
    orq = cena.orq
    async with (
        servidor_no_ar(com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens))) as base,
        Client(f"{base}/mcp/{orq.tokens.emitir(SOFIA)}") as mcp,
    ):
        assert not (await mcp.call_tool("ver_minha_equipe", {})).is_error


async def test_servidor_unico_publica_a_pausa_no_sse(cena: Cena) -> None:
    orq = cena.orq
    async with (
        servidor_no_ar(com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens))) as base,
        httpx.AsyncClient(base_url=base, timeout=5) as c,
        c.stream("GET", "/api/events") as fluxo,
    ):
        # O SSE só recebe o que é publicado depois de assinar; espera a assinatura existir.
        await cena.ate(lambda: bool(orq.eventos._assinantes))
        await c.post("/api/pausar")
        primeiro: dict[str, object] | None = None
        async with asyncio.timeout(5):
            async for linha in fluxo.aiter_lines():
                if linha.startswith("data:"):
                    primeiro = json.loads(linha[5:])
                    break
    assert primeiro is not None and primeiro["pausada"] is True


# ---------- cérebro ----------


async def test_cerebro_grafo_no_busca_e_lacunas(api: httpx.AsyncClient, cena: Cena) -> None:
    from tests.support.cerebro import nota

    raiz = cena.orq.store.raiz
    nota(raiz, "negocio/entidades/pedido", "# Pedido", tipo="entidade", descricao="Uma venda.")
    nota(raiz, "negocio/regras/frete", "Grátis acima de 300.\n\n## Relações\n- aplica_se_a [[pedido]]", tipo="regra")

    grafo = (await api.get("/api/cerebro/grafo", params={"regiao": "cerebro"})).json()
    assert {n["id"] for n in grafo["nos"]} >= {"MAPA", "negocio/entidades/pedido", "negocio/regras/frete"}
    assert {"origem": "negocio/regras/frete", "tipo": "aplica_se_a", "destino": "negocio/entidades/pedido"} in grafo[
        "arestas"
    ]
    assert all(n["regiao"] == "cerebro" for n in grafo["nos"])

    no = (await api.get("/api/cerebro/no", params={"id": "pedido"})).json()
    assert no["id"] == "negocio/entidades/pedido" and no["entrada"][0]["id"] == "negocio/regras/frete"
    assert (await api.get("/api/cerebro/no", params={"id": "fantasma"})).status_code == 404

    achados = (await api.get("/api/cerebro/busca", params={"q": "grátis"})).json()
    assert achados[0]["id"] == "negocio/regras/frete"

    lacunas = (await api.get("/api/cerebro/lacunas")).json()
    assert lacunas["limpo"] and lacunas["orfaos"] == []
    nota(raiz, "padroes/solto", "# Solto", tipo="padrao", descricao="Ninguém liga.")
    assert (await api.get("/api/cerebro/lacunas")).json()["orfaos"] == ["`padroes/solto`"]


async def test_aba_cerebro_e_servida(api: httpx.AsyncClient) -> None:
    assert 'data-r="cerebro"' in (await api.get("/")).text
    assert "export async function telaCerebro" in (await api.get("/js/cerebro.js")).text
