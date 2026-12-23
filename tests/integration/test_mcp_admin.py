from __future__ import annotations

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.store.factory_store import FactoryStore
from tests.support.orquestracao import MontarCena, eco
from tests.support.servidor import chamar_ferramenta as _chamar
from tests.support.servidor import servidor_no_ar


async def test_mcp_admin_exige_token_e_gerencia(fabrica_clonada: FactoryStore, montar_cena: MontarCena) -> None:
    orq = montar_cena(fabrica_clonada, padrao=eco).orq
    token = token_admin()
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token))
    async with servidor_no_ar(asgi) as raiz:
        base = f"{raiz}/admin"
        erro, texto = await _chamar(f"{base}/errado", "admin_listar_personas")
        assert erro and "inválido" in texto
        ok = f"{base}/{token}"
        erro, texto = await _chamar(
            ok,
            "admin_criar_persona",
            nome="Lia",
            funcao="QA",
            provedor="claude",
            modelo="claude-haiku-5-5",
            agente_base="python-developer",
            chefe="Sofia",
        )
        assert not erro, texto
        erro, texto = await _chamar(
            ok, "admin_associar_agente", persona="Lia", agente="python-developer", duplicar=True
        )
        assert not erro and "python-developer-lia" in texto
        erro, texto = await _chamar(ok, "registrar_demanda", titulo="Parser", texto="ler YAML")
        assert not erro and "entregue" in texto
        erro, texto = await _chamar(ok, "admin_listar_personas")
        assert "Lia" in texto
