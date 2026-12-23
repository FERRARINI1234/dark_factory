from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from dark_factory.domain.models import Persona
from dark_factory.orchestrator.retry import PoliticaDeRetry
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.supervisor import AVISO_DESTRAVADA, AVISO_QUEDA
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import cair, travar
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena, mensagem_para, responde_ok


def test_politica_de_retry() -> None:
    p = PoliticaDeRetry((10, 60, 300))
    assert [p.proximo(n) for n in (0, 1, 2, 3, 4)] == [None, 10, 60, 300, None]


@pytest.fixture
def store(fabrica: FactoryStore) -> FactoryStore:
    s = fabrica
    s.salvar_fabrica(replace(s.carregar_fabrica(), timeout_turno_s=5, retries_provedor=(0.01, 0.01, 0.01)))
    s.commit("config")
    return s


def _para_diego(orq: Orquestrador, texto: str) -> None:
    mensagem_para(orq, DIEGO, texto)


async def test_at07_turno_travado_recebe_pedido_de_status_e_depois_trava(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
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


async def test_at08_provedor_cai_e_retoma_pelo_sessao_id_ate_travar(
    store: FactoryStore, montar_cena: MontarCena
) -> None:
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


async def test_at10_retomar_persona_destrava_e_continua(store: FactoryStore, montar_cena: MontarCena) -> None:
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
    assert orq.telemetria.personas[DIEGO].status == "ociosa"


async def test_travada_persiste_entre_instancias(store: FactoryStore, montar_cena: MontarCena) -> None:
    cena = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok})
    cena.orq.supervisor._marcar_travada(DIEGO, "teste")
    await cena.esperar_quieto()
    await cena.orq.parar()
    outro = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok}).orq
    assert outro.supervisor.travada(DIEGO) and outro.telemetria.personas[DIEGO].status == "travada"
