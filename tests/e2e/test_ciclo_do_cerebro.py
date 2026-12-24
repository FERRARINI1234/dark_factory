"""Ciclo de vida do cérebro numa spec real: aviso de cérebro vazio na primeira demanda, a regra que a
persona registra, a revisão que confere o cérebro e a nota de histórico ligada aos nós que a spec tocou.

Orquestrador, git, host local e fluxo de spec são os de produção; só os LLMs são roteiros do FakeAdapter.
"""

from __future__ import annotations

from dark_factory.brain.grafo import Cerebro
from dark_factory.domain.models import Persona, StatusSpec
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.git import commitar, git, pasta_de_trabalho
from tests.support.orquestracao import USO, MontarCena, fluxo_real


def _pela_entrada(orq: Orquestrador, titulo: str) -> None:
    """Como o usuário faz pela CLI ou pela UI: a demanda passa pela entrada (intake) até a Supervisora."""
    orq.ferramentas.admin.registrar_demanda(titulo, f"Demanda: {titulo}", "cli")
    orq.intake.entregar_pendentes()


class Equipe:
    def __init__(self) -> None:
        self.mensagens: dict[str, list[str]] = {"Sofia": [], "Otto": []}

    async def sofia(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        self.mensagens["Sofia"].append(msg)
        f = orq.ferramentas
        if "Demanda" in msg:
            f.criar_spec(eu, "Frete grátis", msg, "frete grátis acima de 300", "testes passam")
            f.criar_tarefa(eu, "SPEC-001", "Calcular frete", "d", "ok", responsavel="Diego")
            f.delegar_tarefa(eu, "Diego", "Faça a T-01", "SPEC-001", "T-01")
        elif "concluiu T-01" in msg:
            await f.integrar_tarefa(eu, "SPEC-001", "T-01")
        return USO

    async def diego(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        if "Faça a T-01" in msg:
            pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-001", "T-01"))
            commitar(pasta, "frete.py", "LIMITE = 300\n")
            f.cerebro.registrar(
                eu.nome,
                "regra",
                "Frete grátis",
                "Pedidos acima de R$ 300 não pagam frete.",
                fontes=["repo:frete.py#L1", "spec:SPEC-001"],
            )
            await f.reportar_conclusao(eu, "SPEC-001", "T-01", "frete.py pronto")
        return USO

    async def otto(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        self.mensagens["Otto"].append(msg)
        if "Revise o PR" in msg:
            await orq.ferramentas.revisar_pr(eu, "SPEC-001", "aprovar", "Ok.")
        return USO


async def test_spec_mergeada_vira_historico_ligado_a_regra_que_ela_tocou(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    store = fabrica_clonada
    equipe = Equipe()
    cena = montar_cena(store, {"Sofia": equipe.sofia, "Diego": equipe.diego, "Otto": equipe.otto}, fluxo=fluxo_real)
    _pela_entrada(cena.orq, "frete grátis")
    await cena.esperar_quieto(prazo=20)

    assert store.obter_spec("SPEC-001").status is StatusSpec.ARQUIVADA
    assert "cérebro do projeto ainda está vazio" in equipe.mensagens["Sofia"][0]
    assert "virou nota no cérebro" in next(m for m in equipe.mensagens["Otto"] if "Revise o PR" in m)

    grafo = Cerebro(store.raiz).recarregar()
    historico = grafo.nos["historico/spec-001"]
    assert historico.tipo == "spec" and "frete.py" in historico.corpo and "T-01 Calcular frete" in historico.corpo
    assert [(a.origem, a.tipo) for a in grafo.entrada["historico/spec-001"]] == [
        ("negocio/regras/frete-gratis", "mudou_em")
    ]
    assert "Histórico no cérebro: `historico/spec-001`" in equipe.mensagens["Sofia"][-1]
    assert "cerebro: histórico da SPEC-001 (1 nó(s) tocado(s))" in git(store.raiz, "log", "--format=%s")


async def test_cerebro_ja_montado_nao_gera_aviso_de_bootstrap(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    from tests.support.cerebro import nota

    nota(fabrica_clonada.raiz, "negocio/glossario", "# Glossário", tipo="glossario", descricao="Termos.")
    fabrica_clonada.commit("cérebro")
    recebidas: list[str] = []

    async def sofia(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        recebidas.append(msg)
        return USO

    cena = montar_cena(fabrica_clonada, {"Sofia": sofia}, fluxo=fluxo_real)
    cena.orq.ferramentas.admin.registrar_demanda("Só olhar", "Nada a fazer.", "cli")
    cena.orq.intake.entregar_pendentes()
    await cena.esperar_quieto()
    assert "Demanda nova" in recebidas[0] and "ainda está vazio" not in recebidas[0]
