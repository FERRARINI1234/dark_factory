"""Uso contínuo de ponta a ponta com o adaptador Fake e o fluxo real (git, gates, host local).

Duas specs seguidas, commits externos na base, duas tarefas em paralelo, um gate que falha uma vez,
um turno travado pego pelo watchdog, um reinício do orquestrador no meio de uma tarefa e a persona
travada retomada pelo dono."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dark_factory.domain.models import Gate, Persona, StatusSpec, StatusTarefa
from dark_factory.mcp_server.tools import _nome_wt
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.fake import travar
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO, RAFA, SOFIA, persona
from tests.support.git import IDENTIDADE, commit_externo, commitar, git, pasta_de_trabalho
from tests.support.orquestracao import USO, Cena, MontarCena, demanda, fluxo_real

GATE = 'if [ -f quebrado.txt ]; then echo "FALHOU: quebrado.txt"; exit 1; fi'


class Equipe:
    """Roteiros de Sofia, Diego, Rafa e Otto; as flags dizem quem trava em cada fase do cenário."""

    def __init__(self) -> None:
        self.rafa_trava = True
        self.diego_trava = True
        self.diego_no_meio = False
        self.gate_falhou = 0

    async def sofia(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        if "Demanda A" in msg:
            f.criar_spec(eu, "Parser", msg, "ler e validar", "testes passam")
            f.criar_tarefa(eu, "SPEC-001", "Ler", "d", "ok", responsavel="Diego")
            f.criar_tarefa(eu, "SPEC-001", "Validar", "d", "ok", responsavel="Rafa")
            f.delegar_tarefa(eu, "Diego", "Faça a T-01", "SPEC-001", "T-01")
            f.delegar_tarefa(eu, "Rafa", "Faça a T-02", "SPEC-001", "T-02")
        elif "Demanda B" in msg:
            f.criar_spec(eu, "Exportar", msg, "exportar", "testes passam")
            f.criar_tarefa(eu, "SPEC-002", "CSV", "d", "ok", responsavel="Diego")
            f.criar_tarefa(eu, "SPEC-002", "JSON", "d", "ok", responsavel="Rafa")
            f.delegar_tarefa(eu, "Rafa", "Faça a SPEC-002/T-02", "SPEC-002", "T-02")
        elif "Rafa travou" in msg:
            f.delegar_tarefa(eu, "Diego", "Faça a SPEC-002/T-01", "SPEC-002", "T-01")
        for spec, tid in (("SPEC-001", "T-01"), ("SPEC-001", "T-02"), ("SPEC-002", "T-01"), ("SPEC-002", "T-02")):
            if f"concluiu {tid}" in msg and spec in msg:
                resposta = await f.integrar_tarefa(eu, spec, tid)
                self.gate_falhou += "Gate de integração falhou" in resposta
        return USO

    async def diego(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        if "Faça a T-01" in msg:
            pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-001", "T-01"))
            commitar(pasta, "quebrado.txt", "esqueci\n")
            commitar(pasta, "ler.py", "ler = 1\n")
            await f.reportar_conclusao(eu, "SPEC-001", "T-01", "ler.py pronto")
        elif "T-01 voltou para você" in msg:
            pasta = orq.worktrees.pasta("SPEC-001", _nome_wt(eu))
            git(pasta, "rm", "-q", "quebrado.txt")
            git(pasta, *IDENTIDADE, "commit", "-qm", "remove quebrado")
            await f.reportar_conclusao(eu, "SPEC-001", "T-01", "corrigido")
        elif "Faça a SPEC-002/T-01" in msg and self.diego_trava:
            pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-002", "T-01"))
            commitar(pasta, "csv.py", "csv = 1\n")
            self.diego_no_meio = True
            return [travar()]  # o processo morre aqui, antes de reportar
        elif "A fábrica reiniciou" in msg and "SPEC-002/T-01" in msg:
            await f.iniciar_tarefa(eu, "SPEC-002", "T-01")
            await f.reportar_conclusao(eu, "SPEC-002", "T-01", "csv.py pronto")
        return USO

    async def rafa(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = orq.ferramentas
        if "Faça a T-02" in msg:
            pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-001", "T-02"))
            commitar(pasta, "validar.py", "validar = 1\n")
            await f.reportar_conclusao(eu, "SPEC-001", "T-02", "validar.py pronto")
        elif "Faça a SPEC-002/T-02" in msg:
            if self.rafa_trava:
                return [travar()]
            pasta = pasta_de_trabalho(await f.iniciar_tarefa(eu, "SPEC-002", "T-02"))
            commitar(pasta, "json_.py", "json_ = 1\n")
            await f.reportar_conclusao(eu, "SPEC-002", "T-02", "json_.py pronto")
        return USO

    async def otto(self, orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        for spec in ("SPEC-001", "SPEC-002"):
            if "Revise o PR" in msg and spec in msg:
                await orq.ferramentas.revisar_pr(eu, spec, "aprovar", "ok")
        return USO

    def montar(self, montar_cena: MontarCena, store: FactoryStore) -> Cena:
        roteiros = {"Sofia": self.sofia, "Diego": self.diego, "Rafa": self.rafa, "Otto": self.otto}
        return montar_cena(store, roteiros, fluxo=fluxo_real)


@pytest.fixture
def store(fabrica_clonada: FactoryStore) -> FactoryStore:
    s = fabrica_clonada
    s.salvar_persona(persona("Rafa", RAFA, SOFIA))
    s.salvar_fabrica(replace(s.carregar_fabrica(), gates=Gate(GATE)))
    s.commit("Rafa e gate")
    return s


async def test_duas_specs_seguidas_sobrevivem_a_gate_watchdog_e_reinicio(
    store: FactoryStore, repo_remoto: Path, tmp_path: Path, montar_cena: MontarCena
) -> None:
    inicio = time.monotonic()
    equipe = Equipe()

    # --- SPEC-001: duas tarefas em paralelo, gate falha uma vez, merge
    cena1 = equipe.montar(montar_cena, store)
    orq1 = cena1.orq
    demanda(orq1, "Demanda A: parser")
    await cena1.ate(lambda: store.obter_spec("SPEC-001").status is StatusSpec.ARQUIVADA)
    assert equipe.gate_falhou == 1

    # --- base anda entre as specs; SPEC-002 começa dela
    commit_externo(repo_remoto, tmp_path / "fora-1", "externo1.py")
    demanda(orq1, "Demanda B: exportar")
    await cena1.ate(lambda: orq1.supervisor.ocupada(RAFA))  # Rafa pendurou no turno

    # --- watchdog: pedido de status, sem resposta, Rafa travada e a Sofia avisada
    agora = datetime.now().astimezone()
    limite = store.carregar_fabrica().timeout_turno_s
    await orq1.supervisor.verificar_turnos(agora + timedelta(seconds=limite + 1))
    await orq1.supervisor.verificar_turnos(agora + timedelta(seconds=2 * limite + 3))
    assert orq1.supervisor.travada(RAFA)

    # --- Sofia passa a SPEC-002/T-01 ao Diego, que trava no meio do turno; a fábrica para com o turno aberto
    await cena1.ate(lambda: equipe.diego_no_meio and orq1.supervisor.ocupada(DIEGO))
    assert store.obter_tarefa("SPEC-002", "T-01").status is StatusTarefa.DOING
    await orq1.parar()
    commit_externo(repo_remoto, tmp_path / "fora-2", "externo2.py")

    # --- reinício: Diego retoma a SPEC-002/T-01; Rafa continua travada até o dono retomá-la
    equipe.diego_trava = False
    equipe.rafa_trava = False
    cena2 = equipe.montar(montar_cena, store)
    orq2 = cena2.orq
    orq2.agendador.retomar_apos_reinicio()
    await cena2.ate(lambda: store.obter_tarefa("SPEC-002", "T-01").status is StatusTarefa.DONE)
    assert orq2.supervisor.travada(RAFA)
    await orq2.supervisor.retomar_persona(RAFA)
    await cena2.ate(lambda: store.obter_spec("SPEC-002").status is StatusSpec.ARQUIVADA)
    await orq2.parar()

    log = git(repo_remoto, "log", "--format=%s", "main").splitlines()
    assert log[:2] == ["T-02: JSON", "T-01: CSV"] and {"T-01: Ler", "T-02: Validar"} <= set(log)
    arquivos = set(git(repo_remoto, "ls-tree", "--name-only", "main").split())
    assert {"ler.py", "validar.py", "csv.py", "json_.py", "externo1.py", "externo2.py"} <= arquivos
    assert "quebrado.txt" not in arquivos
    assert len(list((store.runtime / "gates").rglob("*.log"))) >= 7
    assert time.monotonic() - inicio < 60
