"""Ciclo de uma spec de ponta a ponta: demanda, tarefas, integração, PR, pedido de mudança e merge.

Orquestrador, git, host local e fluxo de spec são os de produção; só os LLMs são roteiros do FakeAdapter.
"""

from __future__ import annotations

from pathlib import Path

from dark_factory.domain.models import Persona, StatusSpec
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.linha_do_tempo import linha_com_custo
from tests.support.git import commitar, git, log_main, pasta_de_trabalho
from tests.support.orquestracao import USO, MontarCena, demanda, fluxo_real


class Equipe:
    """Roteiros deterministas: Sofia planeja e integra, Diego executa, Otto revisa (pede mudança uma vez)."""

    def __init__(self) -> None:
        self.revisoes = 0

    async def sofia(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        if "Demanda" in msg:
            f.criar_spec(eu, "Parser de YAML", msg, "ler YAML", "testes passam")
            f.criar_tarefa(eu, "SPEC-001", "Ler YAML", "d", "ok", responsavel="Diego")
            f.criar_tarefa(eu, "SPEC-001", "Validar YAML", "d", "ok", responsavel="Diego")
            f.delegar_tarefa(eu, "Diego", "Faça a T-01", "SPEC-001", "T-01")
        elif "concluiu T-01" in msg:
            await f.integrar_tarefa(eu, "SPEC-001", "T-01")
            f.delegar_tarefa(eu, "Diego", "Faça a T-02", "SPEC-001", "T-02")
        elif "concluiu T-02" in msg:
            await f.integrar_tarefa(eu, "SPEC-001", "T-02")
        elif "pediu mudanças" in msg:
            f.criar_tarefa(eu, "SPEC-001", "Tratar arquivo vazio", "d", "ok", responsavel="Diego")
            f.delegar_tarefa(eu, "Diego", "Faça a T-03", "SPEC-001", "T-03")
        elif "concluiu T-03" in msg:
            await f.integrar_tarefa(eu, "SPEC-001", "T-03")
        return USO

    async def diego(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        for tid, arquivo in (("T-01", "ler.py"), ("T-02", "validar.py"), ("T-03", "vazio.py")):
            if f"Faça a {tid}" in msg:
                pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-001", tid))
                commitar(pasta, arquivo, f"# {tid}\n")
                await f.reportar_conclusao(eu, "SPEC-001", tid, f"{arquivo} pronto")
        return USO

    async def otto(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        if "Revise o PR" in msg:
            self.revisoes += 1
            if self.revisoes == 1:
                await orq.ferramentas.revisar_pr(eu, "SPEC-001", "pedir_mudancas", "Falta tratar arquivo vazio.")
            else:
                await orq.ferramentas.revisar_pr(eu, "SPEC-001", "aprovar", "Tudo certo.")
        return USO


async def test_demanda_ate_pr_mergeado_com_uma_rodada_de_mudancas(
    fabrica_clonada: FactoryStore, repo_remoto: Path, montar_cena: MontarCena
) -> None:
    store = fabrica_clonada
    equipe = Equipe()
    cena = montar_cena(store, {"Sofia": equipe.sofia, "Diego": equipe.diego, "Otto": equipe.otto}, fluxo=fluxo_real)
    demanda(cena.orq, "Demanda: parser de YAML")
    await cena.esperar_quieto(prazo=20)

    spec = store.obter_spec("SPEC-001")
    assert spec.status is StatusSpec.ARQUIVADA
    assert spec.pr.url == "local://pr/1" and spec.pr.status == "mergeado"
    assert equipe.revisoes == 2

    assert log_main(repo_remoto)[:3] == ["T-03: Tratar arquivo vazio", "T-02: Validar YAML", "T-01: Ler YAML"]
    assert not (store.raiz / "worktrees" / "spec-001").exists()

    linha = [
        (ev["tipo"], ev.get("acao") or ev.get("status") or ev.get("decisao") or ev.get("rotulo"))
        for ev in linha_com_custo(store.runtime, "SPEC-001")
    ]
    marcos = [m for m in linha if m[0] != "commit" and (m[0] != "tarefa" or m[1] in ("criada", "integrada"))]
    commits = [ev for ev in linha_com_custo(store.runtime, "SPEC-001") if ev["tipo"] == "commit"]
    assert [ev["acao"] for ev in commits].count("integrado") == 3 and commits[-1]["acao"] == "mergeado"
    retrato = commits[-1]["commits"]
    assert [c["tarefa"] for c in retrato] == ["T-01", "T-02", "T-03"]
    assert [c["sha"] for c in retrato] == git(repo_remoto, "log", "--reverse", "--format=%H", "-3", "main").split()
    assert all(c["adicionadas"] > 0 and c["arquivos"] for c in retrato)
    assert marcos == [
        ("spec", "em_andamento"),
        ("tarefa", "criada"),
        ("tarefa", "criada"),
        ("tarefa", "integrada"),
        ("tarefa", "integrada"),
        ("spec", "concluida"),
        ("spec", "pr_aberto"),
        ("spec", "em_revisao"),
        ("revisao", "pedir_mudancas"),
        ("spec", "mudancas_pedidas"),
        ("spec", "em_andamento"),
        ("tarefa", "criada"),
        ("tarefa", "integrada"),
        ("spec", "concluida"),
        ("spec", "pr_aberto"),
        ("spec", "em_revisao"),
        ("revisao", "aprovar"),
        ("spec", "aprovada"),
        ("spec", "mergeada"),
        ("spec", "arquivada"),
    ]
    historico = (store.raiz / "cerebro" / "historico" / "spec-001.md").read_text()
    assert "## Como foi" in historico and "revisão do PR: pedir_mudancas" in historico
