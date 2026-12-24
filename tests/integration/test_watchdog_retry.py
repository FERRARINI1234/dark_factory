"""Watchdog de turno e retomada automática: provedor pendurado, provedor que cai e persona travada."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from dark_factory.domain.models import Persona
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.supervisor import AVISO_DESTRAVADA, AVISO_QUEDA
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import cair, travar
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena, mensagem_para, responde_ok


@pytest.fixture
def store(fabrica: FactoryStore) -> FactoryStore:
    """Fábrica com turno de 5 s e três retomadas de 10 ms (o watchdog recebe o relógio pelos testes)."""
    s = fabrica
    s.salvar_fabrica(replace(s.carregar_fabrica(), timeout_turno_s=5, retries_provedor=(0.01, 0.01, 0.01)))
    s.commit("config")
    return s


def _para_diego(orq: Orquestrador, texto: str) -> None:
    mensagem_para(orq, DIEGO, texto)


async def test_turno_pendurado_recebe_pedido_de_status_e_depois_trava_a_persona(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
    """Passado o prazo, o watchdog pede status; passado mais um prazo sem resposta, encerra e trava a persona,
    avisa o chefe, e as mensagens novas ficam na caixa até o dono retomá-la."""

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [travar()] if "trabalhe" in msg else []

    cena = montar_cena(store, {"Diego": diego, "Sofia": responde_ok})
    orq, criados = cena.orq, cena.sessoes
    sup = orq.supervisor
    _para_diego(orq, "trabalhe")
    await cena.ate(lambda: sup.ocupada(DIEGO))
    sessao = sup.sessoes[DIEGO]

    inicio = sessao.turno_desde
    assert inicio is not None
    await sup.verificar_turnos(inicio + timedelta(seconds=4))
    assert sessao.alertada_em is None
    await sup.verificar_turnos(inicio + timedelta(seconds=6))
    assert sessao.alertada_em is not None
    # O turno pendurado nunca termina (travar()), então o pedido de status fica na fila do adaptador.
    assert criados["Diego"][0]._turnos.qsize() == 1

    await sup.verificar_turnos(inicio + timedelta(seconds=12))
    assert DIEGO not in sup.sessoes and sup.travada(DIEGO)
    assert orq.telemetria.personas[DIEGO].status == "travada"
    await cena.esperar_quieto()
    aviso = [m for m in criados["Sofia"][0].recebidas if "travou" in m]
    assert aviso and "Diego travou" in aviso[0]

    _para_diego(orq, "mais trabalho")
    await cena.esperar_ocioso()
    assert DIEGO not in sup.sessoes and orq.mailbox.pendentes(DIEGO)


async def test_provedor_que_cai_e_retomado_pelo_sessao_id_ate_esgotar_as_tentativas(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
    """Duas quedas seguidas e a sessão volta, com o aviso e a última entrada. Depois, quedas sem fim:
    3 retomadas e, na 4ª queda, a persona trava."""
    quedas = {"n": 0}

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if quedas["n"] < 2:
            quedas["n"] += 1
            return [cair(137)]
        return [AdapterEvent("texto", {"texto": "voltei"})]

    cena = montar_cena(store, {"Diego": diego, "Sofia": responde_ok})
    orq, criados = cena.orq, cena.sessoes
    _para_diego(orq, "trabalhe na T-01")
    await cena.esperar_quieto()

    adaptadores = criados["Diego"]
    assert len(adaptadores) == 3
    primeiro = adaptadores[0].sessao_id
    assert all(a.retomou_de == primeiro for a in adaptadores[1:])
    assert adaptadores[2].recebidas[0].startswith(AVISO_QUEDA) and "trabalhe na T-01" in adaptadores[2].recebidas[0]
    assert orq.supervisor.estados.ler(DIEGO).tentativas == 0
    assert not orq.supervisor.travada(DIEGO)

    quedas["n"] = -10
    _para_diego(orq, "de novo")
    await cena.esperar_quieto()
    assert len(criados["Diego"]) == 3 + 3  # a sessão viva cai e é retomada 3 vezes; a 4ª queda trava
    assert orq.supervisor.travada(DIEGO)
    assert "caiu 3 vezes" in (orq.supervisor.estados.ler(DIEGO).motivo or "")


async def test_dono_retoma_persona_travada_e_ela_continua_a_mesma_sessao(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
    travado = {"sim": True}

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if travado["sim"]:
            return [travar()]
        return [AdapterEvent("texto", {"texto": "continuei"})]

    cena = montar_cena(store, {"Diego": diego, "Sofia": responde_ok})
    orq, criados = cena.orq, cena.sessoes
    _para_diego(orq, "trabalhe")
    await cena.ate(lambda: orq.supervisor.ocupada(DIEGO))
    await orq.supervisor.travar(DIEGO, "teste")
    assert orq.supervisor.travada(DIEGO)

    travado["sim"] = False
    await orq.supervisor.retomar_persona(DIEGO)
    await cena.esperar_quieto()
    assert not orq.supervisor.travada(DIEGO)
    ultimo = criados["Diego"][-1]
    assert ultimo.retomou_de == criados["Diego"][0].sessao_id
    assert ultimo.recebidas[0].startswith(AVISO_DESTRAVADA)
    assert orq.telemetria.personas[DIEGO].status == "aguardando_ordens"  # retomada, sem tarefa: aguarda ordens


async def test_persona_travada_continua_travada_depois_de_reiniciar(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
    cena = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok})
    cena.orq.supervisor._marcar_travada(DIEGO, "teste")
    await cena.esperar_quieto()
    await cena.orq.parar()
    outro = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok}).orq
    assert outro.supervisor.travada(DIEGO) and outro.telemetria.personas[DIEGO].status == "travada"


async def test_fabrica_pausada_nao_reabre_a_sessao_que_caiu_e_retoma_ao_voltar(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
    """Reabrir sessão é gastar: com a fábrica pausada, a retomada espera. Ao retomar a fábrica, a persona
    volta na mesma sessão, com o aviso de queda e a última entrada."""
    caiu = {"sim": False}

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if not caiu["sim"]:
            caiu["sim"] = True
            orq.pausar()  # o dono pausa enquanto o turno roda; em seguida o provedor cai
            return [cair(137)]
        return [AdapterEvent("texto", {"texto": "voltei"})]

    cena = montar_cena(store, {"Diego": diego, "Sofia": responde_ok})
    orq, criados = cena.orq, cena.sessoes
    _para_diego(orq, "trabalhe na T-01")
    await cena.esperar_ocioso()
    assert len(criados["Diego"]) == 1, "pausada, a fábrica não pode reabrir a sessão"
    assert not orq.supervisor.travada(DIEGO)

    orq.retomar()
    await cena.esperar_quieto()
    assert len(criados["Diego"]) == 2
    segunda = criados["Diego"][1]
    assert segunda.retomou_de == criados["Diego"][0].sessao_id
    assert any(AVISO_QUEDA in m and "trabalhe na T-01" in m for m in segunda.recebidas)


async def test_retomada_agendada_conta_como_trabalho_em_andamento(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    """Entre a queda e a retomada não há turno nem entrega, mas a fábrica não está quieta: vai retomar."""
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), retries_provedor=(0.3,)))
    fabrica.commit("config")

    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [cair(137)] if "trabalhe" in msg else []

    cena = montar_cena(fabrica, {"Diego": diego, "Sofia": responde_ok})
    _para_diego(cena.orq, "trabalhe")
    await cena.ate(lambda: DIEGO in cena.orq.supervisor.retomadas_pendentes)
    assert cena.orq.agendador.em_andamento
    await cena.esperar_quieto()
    assert not cena.orq.supervisor.retomadas_pendentes and len(cena.sessoes["Diego"]) == 2
