"""A fábrica reiniciada (kill -9 no meio do trabalho) retoma só quem tinha pendência, pelo sessao_id."""

from __future__ import annotations

from dataclasses import replace

from dark_factory.domain.models import Persona, StatusTarefa, TipoMensagem
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import travar
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, SOFIA
from tests.support.orquestracao import MontarCena, mensagem_para, responde_ok


async def test_reinicio_no_meio_da_tarefa_retoma_a_sessao_com_a_lista_de_pendencias(
    fabrica: FactoryStore, montar_cena: MontarCena
) -> None:
    store = fabrica

    async def diego_trabalhando(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [travar()]  # o processo vai "morrer" no meio deste turno

    cena1 = montar_cena(store, {"Diego": diego_trabalhando, "Sofia": responde_ok, "Otto": responde_ok})
    orq1, criados1 = cena1.orq, cena1.sessoes
    f = orq1.ferramentas
    sofia = store.obter_persona(SOFIA)
    f.criar_spec(sofia, "Parser", "d", "o", "p")
    f.criar_tarefa(sofia, "SPEC-001", "Ler YAML", "d", "p", responsavel="Diego")
    t = store.listar_tarefas("SPEC-001")[0]
    store.salvar_tarefa(replace(t, status=StatusTarefa.DOING))
    mensagem_para(orq1, DIEGO, "faça a T-01", de=SOFIA, tipo=TipoMensagem.DELEGACAO, spec="SPEC-001")
    await cena1.ate(lambda: orq1.supervisor.ocupada(DIEGO))
    sessao_antiga = criados1["Diego"][0].sessao_id
    # kill -9: nada de parar() nem de fim de turno; o próximo orquestrador lê só os arquivos.

    cena2 = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok, "Otto": responde_ok})
    orq2, criados2 = cena2.orq, cena2.sessoes
    orq2.agendador.retomar_apos_reinicio()
    await cena2.esperar_quieto()

    diego = criados2["Diego"][0]
    assert diego.retomou_de == sessao_antiga
    aviso = diego.recebidas[0]
    assert "A fábrica reiniciou" in aviso and 'SPEC-001/T-01 "Ler YAML"' in aviso and "faça a T-01" in aviso
    assert "Sofia" not in criados2 and "Otto" not in criados2  # sem pendências, ninguém mais acorda
    assert not orq2.supervisor.estados.ler(DIEGO).em_turno


async def test_reinicio_sem_pendencias_nao_retoma_ninguem(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    store = fabrica
    cena = montar_cena(store, {"Diego": responde_ok, "Sofia": responde_ok, "Otto": responde_ok})
    cena.orq.agendador.retomar_apos_reinicio()
    await cena.esperar_quieto()
    assert cena.sessoes == {}
