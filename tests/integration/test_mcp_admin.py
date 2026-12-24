"""MCP de administração (`/admin/<token>`): o dono gerencia a fábrica de fora, por um cliente MCP."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.store.factory_store import FactoryStore
from tests.support.orquestracao import MontarCena, eco
from tests.support.servidor import chamar_ferramenta, servidor_no_ar


@pytest.fixture
async def base_admin(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> AsyncIterator[str]:
    """URL `.../admin` do servidor no ar; o token válido é o de `token_admin()`."""
    orq = montar_cena(fabrica_clonada, padrao=eco).orq
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        yield f"{raiz}/admin"


async def test_token_errado_e_recusado(base_admin: str) -> None:
    erro, texto = await chamar_ferramenta(f"{base_admin}/errado", "admin_listar_personas")
    assert erro and "inválido" in texto


async def test_admin_cria_persona_que_passa_a_aparecer_na_lista(base_admin: str) -> None:
    url = f"{base_admin}/{token_admin()}"
    erro, texto = await chamar_ferramenta(
        url,
        "admin_criar_persona",
        nome="Lia",
        funcao="QA",
        provedor="claude",
        modelo="claude-haiku-5-5",
        agente_base="python-developer",
        chefe="Sofia",
    )
    assert not erro, texto
    _, texto = await chamar_ferramenta(url, "admin_listar_personas")
    assert "Lia" in texto


async def test_admin_associa_copia_do_agente_a_persona(base_admin: str) -> None:
    url = f"{base_admin}/{token_admin()}"
    await chamar_ferramenta(
        url,
        "admin_criar_persona",
        nome="Lia",
        funcao="QA",
        provedor="claude",
        modelo="claude-haiku-5-5",
        agente_base="python-developer",
        chefe="Sofia",
    )
    erro, texto = await chamar_ferramenta(
        url, "admin_associar_agente", persona="Lia", agente="python-developer", duplicar=True
    )
    assert not erro and "python-developer-lia" in texto


async def test_admin_registra_demanda_entregue_a_supervisora(base_admin: str) -> None:
    erro, texto = await chamar_ferramenta(
        f"{base_admin}/{token_admin()}", "registrar_demanda", titulo="Parser", texto="ler YAML"
    )
    assert not erro and "entregue" in texto
