"""MCP das personas (`/mcp/<token>`): o mesmo servidor HTTP que Claude e Cursor usam, falando MCP de verdade."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest

from dark_factory.domain.models import StatusTarefa
from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.mcp_server.server import Tokens, app_mcp, criar_servidor_mcp
from dark_factory.mcp_server.tools import FerramentasFabrica
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore
from tests.support.dubles import CorreioMemoria, FluxoNulo
from tests.support.equipe import DIEGO, SOFIA
from tests.support.git import commitar, pasta_de_trabalho
from tests.support.servidor import chamar_ferramenta as _chamar
from tests.support.servidor import servidor_no_ar


@dataclass
class Ambiente:
    """Servidor MCP no ar sobre uma fábrica clonada, com correio em memória e sem fluxo de PR."""

    url: str
    tokens: Tokens
    store: FactoryStore
    worktrees: Worktrees
    correio: CorreioMemoria


@pytest.fixture
async def amb(fabrica_clonada: FactoryStore) -> AsyncIterator[Ambiente]:
    store = fabrica_clonada
    wt = Worktrees(store.raiz)
    correio = CorreioMemoria()
    ferramentas = FerramentasFabrica(store, wt, Integracao(wt), correio, FluxoNulo(), EventBus())
    tokens = Tokens()
    _, app = app_mcp(criar_servidor_mcp(ferramentas, tokens))
    async with servidor_no_ar(app) as base:
        yield Ambiente(f"{base}/mcp", tokens, store, wt, correio)


def _url(amb: Ambiente, persona: str) -> str:
    """URL do MCP com um token emitido para `persona`, como o supervisor faz ao abrir a sessão."""
    return f"{amb.url}/{amb.tokens.emitir(persona)}"


async def test_token_desconhecido_e_recusado(amb: Ambiente) -> None:
    erro, texto = await _chamar(f"{amb.url}/inexistente", "ver_minha_equipe")
    assert erro and "Sessão desconhecida" in texto


async def test_supervisora_ve_a_equipe_inteira(amb: Ambiente) -> None:
    erro, texto = await _chamar(_url(amb, SOFIA), "ver_minha_equipe")
    assert not erro and "Diego" in texto and "Otto" in texto


async def test_so_a_supervisora_cria_spec(amb: Ambiente) -> None:
    erro, texto = await _chamar(
        _url(amb, DIEGO), "criar_spec", titulo="x", demanda="d", objetivo="o", definicao_de_pronto="p"
    )
    assert erro and "Só o Supervisor" in texto


async def test_ciclo_da_spec_a_tarefa_integrada_pelo_mcp(amb: Ambiente) -> None:
    """Sofia cria spec e tarefa; Diego inicia, commita e reporta; só Sofia, a revisora, pode integrar."""
    sofia, diego = _url(amb, SOFIA), _url(amb, DIEGO)

    erro, _ = await _chamar(sofia, "criar_spec", titulo="Parser", demanda="d", objetivo="o", definicao_de_pronto="p")
    assert not erro
    erro, texto = await _chamar(
        sofia,
        "criar_tarefa",
        spec_id="SPEC-001",
        titulo="Ler YAML",
        descricao="d",
        definicao_de_pronto="testes",
        responsavel="Diego",
    )
    assert not erro, texto

    erro, texto = await _chamar(diego, "iniciar_tarefa", spec_id="SPEC-001", tarefa_id="T-01")
    assert not erro, texto
    commitar(pasta_de_trabalho(texto), "parser.py", "def ler():\n    return {}\n")

    erro, _ = await _chamar(diego, "reportar_conclusao", spec_id="SPEC-001", tarefa_id="T-01", resumo="feito")
    assert not erro
    assert amb.correio.mensagens[-1].para == SOFIA

    erro, texto = await _chamar(diego, "integrar_tarefa", spec_id="SPEC-001", tarefa_id="T-01")
    assert erro and "não está aguardando a sua revisão" in texto

    erro, texto = await _chamar(sofia, "integrar_tarefa", spec_id="SPEC-001", tarefa_id="T-01")
    assert not erro, texto
    tarefa = amb.store.obter_tarefa("SPEC-001", "T-01")
    assert tarefa.status is StatusTarefa.DONE and tarefa.commit
    tarefas_do_diego = next((amb.store.raiz / "personas").glob(f"{DIEGO}-*")) / "TAREFAS.md"
    assert "SPEC-001 T-01 Ler YAML" in tarefas_do_diego.read_text()


async def test_aprendizado_geral_vai_para_a_memoria_e_para_o_cerebro(amb: Ambiente) -> None:
    erro, texto = await _chamar(_url(amb, DIEGO), "registrar_aprendizado", texto="O repo usa uv.", geral=True)
    assert not erro and "cérebro" in texto
    assert any("O repo usa uv." in a.read_text() for a in (amb.store.raiz / "cerebro" / "notas").glob("*.md"))
    assert "O repo usa uv." in amb.store.ler_memoria(DIEGO)


async def test_so_quem_tem_permissao_cria_persona_e_ela_nasce_abaixo_de_quem_criou(amb: Ambiente) -> None:
    sofia, diego = _url(amb, SOFIA), _url(amb, DIEGO)
    args = {
        "nome": "Bruno",
        "funcao": "QA",
        "provedor": "claude",
        "modelo": "claude-haiku-5-5",
        "agente_base": "python-developer",
    }
    erro, texto = await _chamar(diego, "criar_persona", **args)
    assert erro and "permissão" in texto
    erro, texto = await _chamar(sofia, "criar_persona", **args)
    assert not erro, texto
    bruno = next(p for p in amb.store.listar_personas() if p.nome == "Bruno")
    assert bruno.superior == SOFIA and bruno.criado_por == SOFIA
