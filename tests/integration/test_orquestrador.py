from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from dark_factory.domain.models import Mensagem, Persona, StatusTarefa, TipoMensagem
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore, agora
from tests.fakes import DIEGO, SOFIA, FluxoNulo, commitar, fabrica_com_equipe

Roteiro = Callable[[Orquestrador, Persona, str], Awaitable[list[AdapterEvent]]]


def montar(store: FactoryStore, roteiros: dict[str, Roteiro]) -> tuple[Orquestrador, dict[str, list[FakeAdapter]]]:
    criados: dict[str, list[FakeAdapter]] = {}
    ref: list[Orquestrador] = []

    def criar(persona: Persona) -> FakeAdapter:
        async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
            return await roteiros[persona.nome](ref[0], persona, msg)

        a = FakeAdapter(roteiro)
        criados.setdefault(persona.nome, []).append(a)
        return a

    orq = Orquestrador.montar(store, "http://127.0.0.1:1/mcp", criar, lambda _: FluxoNulo())
    ref.append(orq)
    return orq, criados


def demanda(orq: Orquestrador, texto: str) -> None:
    orq.mailbox.entregar(
        Mensagem(
            id=str(uuid.uuid4()), de="usuario", para=SOFIA, tipo=TipoMensagem.SISTEMA, texto=texto, criada_em=agora()
        )
    )


async def esperar_quieto(orq: Orquestrador, limite: float = 10.0) -> None:
    fim = asyncio.get_running_loop().time() + limite
    estavel = 0
    while estavel < 5:
        if asyncio.get_running_loop().time() > fim:
            raise TimeoutError("o orquestrador não sossegou")
        pendente = any(orq.mailbox.pendentes(p.uuid) for p in orq.store.listar_personas())
        estavel = 0 if (orq.agendador.em_andamento or pendente) else estavel + 1
        await asyncio.sleep(0.02)


async def sofia(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    f = orq.ferramentas
    if "Demanda" in msg:
        f.criar_spec(eu, "Parser", msg, "ler YAML", "testes passam")
        f.criar_tarefa(eu, "SPEC-001", "Ler YAML", "d", "testes", responsavel="Diego")
        f.delegar_tarefa(eu, "Diego", "Faça a T-01", "SPEC-001", "T-01")
    elif "concluiu T-01" in msg:
        await f.integrar_tarefa(eu, "SPEC-001", "T-01")
    return [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    f = orq.ferramentas
    if "Faça a T-01" in msg:
        texto = await f.iniciar_tarefa(eu, "SPEC-001", "T-01")
        pasta = Path(texto.split("Trabalhe em: ")[1].split(" (branch")[0])
        commitar(pasta, "parser.py", "def ler():\n    return {}\n")
        f.reportar_conclusao(eu, "SPEC-001", "T-01", "parser pronto")
    return [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


async def nada(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    return []


@pytest.fixture
async def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    from dark_factory.git_svc.worktrees import Worktrees

    await Worktrees(s.raiz).clonar(str(repo_remoto))
    return s


async def test_demanda_vira_tarefa_integrada(store: FactoryStore) -> None:
    orq, criados = montar(store, {"Sofia": sofia, "Diego": diego, "Otto": nada})
    demanda(orq, "Demanda: criar parser de YAML")
    await esperar_quieto(orq)
    t = store.obter_tarefa("SPEC-001", "T-01")
    assert t.status is StatusTarefa.DONE and t.commit
    assert len(criados["Sofia"]) == 1 and len(criados["Diego"]) == 1
    assert orq.telemetria.custo_total == pytest.approx(0.001 * 4)
    assert list((store.runtime / "traces").glob("*.jsonl"))
    contexto = (store.runtime / "sessoes" / DIEGO / "contexto.md").read_text()
    assert "Você é **Diego**" in contexto and "Chefe: Sofia" in contexto
    await orq.parar()


async def test_renovacao_de_contexto_por_handoff(store: FactoryStore) -> None:
    async def gulosa(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if "registrar_handoff" in msg:
            orq.ferramentas.registrar_handoff(eu, "Estava no parser; faltam testes.")
            return []
        contexto = 110_000 if "Demanda" in msg else 2_000
        return [AdapterEvent("uso", tokens_in=1, tokens_out=1, contexto=contexto)]

    orq, criados = montar(store, {"Sofia": gulosa, "Diego": nada, "Otto": nada})
    demanda(orq, "Demanda: algo grande")
    await esperar_quieto(orq)
    assert len(criados["Sofia"]) == 2
    nova = criados["Sofia"][1]
    assert "Sessão renovada" in nova.recebidas[0]
    assert "faltam testes" in (store.runtime / "sessoes" / SOFIA / "contexto.md").read_text()
    await orq.parar()


async def test_pausada_nao_acorda_e_teto_pausa(store: FactoryStore) -> None:
    orq, criados = montar(store, {"Sofia": nada, "Diego": nada, "Otto": nada})
    orq.pausar()
    demanda(orq, "Demanda: x")
    await asyncio.sleep(0.1)
    assert "Sofia" not in criados
    orq.freios.teto_usd = 0.0015
    orq.retomar()
    await esperar_quieto(orq)
    assert len(criados["Sofia"]) == 1
    demanda(orq, "Demanda: y")
    demanda(orq, "Demanda: z")
    await esperar_quieto(orq)
    assert orq.freios.pausada and "teto" in (orq.freios.motivo or "")
    await orq.parar()
