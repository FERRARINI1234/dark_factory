from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Mensagem, Persona, StatusTarefa, TipoMensagem
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import travar
from dark_factory.store.factory_store import FactoryStore, agora
from tests.fakes import DIEGO, SOFIA, fabrica_com_equipe
from tests.integration.test_orquestrador import esperar_quieto, montar


@pytest.fixture
def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    return fabrica_com_equipe(tmp_path / "fab", repo_remoto)


async def _ok(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    return [AdapterEvent("texto", {"texto": "ok"})]


async def test_at09_reinicio_no_meio_da_spec_retoma_a_sessao_com_as_pendencias(store: FactoryStore) -> None:
    async def diego_trabalhando(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [travar()]  # o processo vai "morrer" no meio deste turno

    orq1, criados1 = montar(store, {"Diego": diego_trabalhando, "Sofia": _ok, "Otto": _ok})
    f = orq1.ferramentas
    sofia = store.obter_persona(SOFIA)
    f.criar_spec(sofia, "Parser", "d", "o", "p")
    f.criar_tarefa(sofia, "SPEC-001", "Ler YAML", "d", "p", responsavel="Diego")
    t = store.listar_tarefas("SPEC-001")[0]
    store.salvar_tarefa(replace(t, status=StatusTarefa.DOING))
    orq1.mailbox.entregar(
        Mensagem(str(uuid.uuid4()), SOFIA, DIEGO, TipoMensagem.DELEGACAO, "faça a T-01", agora(), spec="SPEC-001")
    )
    await asyncio.sleep(0.1)
    sessao_antiga = criados1["Diego"][0].sessao_id
    assert orq1.supervisor.ocupada(DIEGO)
    # kill -9: nada de parar() nem de fim de turno; o próximo orquestrador lê só os arquivos.

    orq2, criados2 = montar(store, {"Diego": _ok, "Sofia": _ok, "Otto": _ok})
    orq2.agendador.retomar_apos_reinicio()
    await esperar_quieto(orq2)

    diego = criados2["Diego"][0]
    assert diego.retomou_de == sessao_antiga
    aviso = diego.recebidas[0]
    assert "A fábrica reiniciou" in aviso and 'SPEC-001/T-01 "Ler YAML"' in aviso and "faça a T-01" in aviso
    assert "Sofia" not in criados2 and "Otto" not in criados2  # sem pendências, ninguém mais acorda
    assert not orq2.supervisor.estados.ler(DIEGO).em_turno
    await orq2.parar()
    await orq1.parar()


async def test_reinicio_sem_pendencias_nao_retoma_ninguem(store: FactoryStore) -> None:
    orq, criados = montar(store, {"Diego": _ok, "Sofia": _ok, "Otto": _ok})
    orq.agendador.retomar_apos_reinicio()
    await esperar_quieto(orq)
    assert criados == {}
    await orq.parar()
