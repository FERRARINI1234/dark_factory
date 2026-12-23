from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from dark_factory.domain.models import Mensagem, Persona, TipoMensagem
from dark_factory.orchestrator.retry import PoliticaDeRetry
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.supervisor import AVISO_DESTRAVADA, AVISO_QUEDA
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import cair, travar
from dark_factory.store.factory_store import FactoryStore, agora
from tests.fakes import DIEGO, fabrica_com_equipe
from tests.integration.test_orquestrador import esperar_quieto, montar


def test_politica_de_retry() -> None:
    p = PoliticaDeRetry((10, 60, 300))
    assert [p.proximo(n) for n in (0, 1, 2, 3, 4)] == [None, 10, 60, 300, None]


@pytest.fixture
def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    s.salvar_fabrica(replace(s.carregar_fabrica(), timeout_turno_s=5, retries_provedor=(0.01, 0.01, 0.01)))
    s.commit("config")
    return s


def _para_diego(orq: Orquestrador, texto: str) -> None:
    orq.mailbox.entregar(Mensagem(str(uuid.uuid4()), "usuario", DIEGO, TipoMensagem.MENSAGEM, texto, agora()))


async def _ok(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
    return [AdapterEvent("texto", {"texto": "ok"})]


async def test_at07_turno_travado_recebe_pedido_de_status_e_depois_trava(store: FactoryStore) -> None:
    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [travar()] if "trabalhe" in msg else []

    orq, criados = montar(store, {"Diego": diego, "Sofia": _ok})
    _para_diego(orq, "trabalhe")
    await asyncio.sleep(0.1)
    sup = orq.supervisor
    sessao = sup.sessoes[DIEGO]
    assert sessao.ocupada

    inicio = sessao.turno_desde
    assert inicio is not None
    await sup.verificar_turnos(inicio + timedelta(seconds=4))
    assert sessao.alertada_em is None
    await sup.verificar_turnos(inicio + timedelta(seconds=6))
    assert sessao.alertada_em is not None
    await asyncio.sleep(0.05)
    assert criados["Diego"][0]._turnos.qsize() == 1  # o pedido de status ficou na fila do turno pendurado

    await sup.verificar_turnos(inicio + timedelta(seconds=12))
    assert DIEGO not in sup.sessoes and sup.travada(DIEGO)
    assert orq.telemetria.personas[DIEGO].status == "travada"
    await esperar_quieto(orq)
    aviso = [m for m in criados["Sofia"][0].recebidas if "travou" in m]
    assert aviso and "Diego travou" in aviso[0]

    _para_diego(orq, "mais trabalho")
    await asyncio.sleep(0.1)
    assert DIEGO not in sup.sessoes and orq.mailbox.pendentes(DIEGO)
    await orq.parar()


async def test_at08_provedor_cai_e_retoma_pelo_sessao_id_ate_travar(store: FactoryStore) -> None:
    quedas = {"n": 0}

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if quedas["n"] < 2:
            quedas["n"] += 1
            return [cair(137)]
        return [AdapterEvent("texto", {"texto": "voltei"})]

    orq, criados = montar(store, {"Diego": diego, "Sofia": _ok})
    _para_diego(orq, "trabalhe na T-01")
    await esperar_quieto(orq)

    adaptadores = criados["Diego"]
    assert len(adaptadores) == 3
    primeiro = adaptadores[0].sessao_id
    assert all(a.retomou_de == primeiro for a in adaptadores[1:])
    assert adaptadores[2].recebidas[0].startswith(AVISO_QUEDA) and "trabalhe na T-01" in adaptadores[2].recebidas[0]
    assert orq.supervisor.estados.ler(DIEGO).tentativas == 0
    assert not orq.supervisor.travada(DIEGO)

    quedas["n"] = -10
    _para_diego(orq, "de novo")
    await esperar_quieto(orq)
    assert len(criados["Diego"]) == 3 + 3  # a sessão viva cai e é retomada 3 vezes; a 4ª queda trava
    assert orq.supervisor.travada(DIEGO)
    assert "caiu 3 vezes" in (orq.supervisor.estados.ler(DIEGO).motivo or "")
    await orq.parar()


async def test_at10_retomar_persona_destrava_e_continua(store: FactoryStore) -> None:
    travado = {"sim": True}

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if travado["sim"]:
            return [travar()]
        return [AdapterEvent("texto", {"texto": "continuei"})]

    orq, criados = montar(store, {"Diego": diego, "Sofia": _ok})
    _para_diego(orq, "trabalhe")
    await asyncio.sleep(0.1)
    await orq.supervisor.travar(DIEGO, "teste")
    assert orq.supervisor.travada(DIEGO)

    travado["sim"] = False
    await orq.supervisor.retomar_persona(DIEGO)
    await esperar_quieto(orq)
    assert not orq.supervisor.travada(DIEGO)
    ultimo = criados["Diego"][-1]
    assert ultimo.retomou_de == criados["Diego"][0].sessao_id
    assert ultimo.recebidas[0].startswith(AVISO_DESTRAVADA)
    assert orq.telemetria.personas[DIEGO].status == "ociosa"
    await orq.parar()


async def test_travada_persiste_entre_instancias(store: FactoryStore) -> None:
    orq, _ = montar(store, {"Diego": _ok, "Sofia": _ok})
    orq.supervisor._marcar_travada(DIEGO, "teste")
    await esperar_quieto(orq)
    await orq.parar()
    outro, _ = montar(store, {"Diego": _ok, "Sofia": _ok})
    assert outro.supervisor.travada(DIEGO) and outro.telemetria.personas[DIEGO].status == "travada"
