"""C6: uso contínuo de ponta a ponta com o adaptador Fake e o fluxo real (git, gates, host local).

Duas specs seguidas, commits externos na base, duas tarefas em paralelo, um gate que falha uma vez,
um turno travado pego pelo watchdog, um reinício do orquestrador no meio de uma tarefa e a persona
travada retomada pelo dono."""

from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dark_factory.domain.models import Gate, Persona, StatusSpec, StatusTarefa
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.host_svc import escolher_host
from dark_factory.mcp_server.tools import _nome_wt
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.spec_flow import FluxoDeSpec
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter, travar
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado
from tests.fakes import DIEGO, SOFIA, commitar, fabrica_com_equipe, persona
from tests.integration.test_orquestrador import demanda

RAFA = "dddddddd-0000-0000-0000-000000000004"
GATE = 'if [ -f quebrado.txt ]; then echo "FALHOU: quebrado.txt"; exit 1; fi'
USO = [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


def _pasta(texto: str) -> Path:
    return Path(texto.split("Trabalhe em: ")[1].split(" (branch")[0])


def _git(pasta: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=pasta, check=True, capture_output=True, text=True).stdout


def _avaliar(condicao: Callable[[], bool]) -> bool:
    try:
        return condicao()
    except NaoEncontrado:
        return False


async def ate(condicao: Callable[[], bool], limite: float = 15.0) -> None:
    fim = time.monotonic() + limite
    while not _avaliar(condicao):
        if time.monotonic() > fim:
            raise TimeoutError("a condição não chegou")
        await asyncio.sleep(0.02)


class Equipe:
    def __init__(self) -> None:
        self.orq: Orquestrador | None = None
        self.rafa_trava = True
        self.diego_trava = True
        self.diego_no_meio = False
        self.gate_falhou = 0

    @property
    def f(self):  # type: ignore[no-untyped-def]
        assert self.orq
        return self.orq.ferramentas

    async def sofia(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = self.f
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

    async def diego(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = self.f
        if "Faça a T-01" in msg:
            pasta = _pasta(await f.iniciar_tarefa(eu, "SPEC-001", "T-01"))
            commitar(pasta, "quebrado.txt", "esqueci\n")
            commitar(pasta, "ler.py", "ler = 1\n")
            f.reportar_conclusao(eu, "SPEC-001", "T-01", "ler.py pronto")
        elif "T-01 voltou para você" in msg:
            assert self.orq
            pasta = self.orq.worktrees.pasta("SPEC-001", _nome_wt(eu))
            _git(pasta, "rm", "-q", "quebrado.txt")
            _git(pasta, "-c", "user.name=d", "-c", "user.email=d@d", "commit", "-qm", "remove quebrado")
            f.reportar_conclusao(eu, "SPEC-001", "T-01", "corrigido")
        elif "Faça a SPEC-002/T-01" in msg and self.diego_trava:
            pasta = _pasta(await f.iniciar_tarefa(eu, "SPEC-002", "T-01"))
            commitar(pasta, "csv.py", "csv = 1\n")
            self.diego_no_meio = True
            return [travar()]  # o processo morre aqui, antes de reportar
        elif "A fábrica reiniciou" in msg and "SPEC-002/T-01" in msg:
            await f.iniciar_tarefa(eu, "SPEC-002", "T-01")
            f.reportar_conclusao(eu, "SPEC-002", "T-01", "csv.py pronto")
        return USO

    async def rafa(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        f = self.f
        if "Faça a T-02" in msg:
            pasta = _pasta(await f.iniciar_tarefa(eu, "SPEC-001", "T-02"))
            commitar(pasta, "validar.py", "validar = 1\n")
            f.reportar_conclusao(eu, "SPEC-001", "T-02", "validar.py pronto")
        elif "Faça a SPEC-002/T-02" in msg:
            if self.rafa_trava:
                return [travar()]
            pasta = _pasta(await f.iniciar_tarefa(eu, "SPEC-002", "T-02"))
            commitar(pasta, "json_.py", "json_ = 1\n")
            f.reportar_conclusao(eu, "SPEC-002", "T-02", "json_.py pronto")
        return USO

    async def otto(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        for spec in ("SPEC-001", "SPEC-002"):
            if "Revise o PR" in msg and spec in msg:
                await self.f.revisar_pr(eu, spec, "aprovar", "ok")
        return USO

    def montar(self, store: FactoryStore) -> Orquestrador:
        roteiros = {"Sofia": self.sofia, "Diego": self.diego, "Rafa": self.rafa, "Otto": self.otto}

        def criar(p: Persona) -> FakeAdapter:
            async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
                return await roteiros[p.nome](p, msg)

            return FakeAdapter(roteiro)

        def fluxo(o: Orquestrador) -> FluxoDeSpec:
            return FluxoDeSpec(
                o.store, o.worktrees, escolher_host(o.store.carregar_fabrica()), o.mailbox, o.eventos, o.integracao
            )

        self.orq = Orquestrador.montar(store, "http://127.0.0.1:1/mcp", criar, fluxo)
        return self.orq


@pytest.fixture
async def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    s.salvar_persona(persona("Rafa", RAFA, SOFIA))
    s.salvar_fabrica(replace(s.carregar_fabrica(), gates=Gate(GATE)))
    s.commit("Rafa e gate")
    await Worktrees(s.raiz).clonar(str(repo_remoto))
    return s


def _commit_externo(tmp: Path, remoto: Path, arquivo: str) -> None:
    fora = tmp / f"fora-{arquivo}"
    subprocess.run(["git", "clone", "-q", str(remoto), str(fora)], check=True)
    commitar(fora, arquivo, "x = 1\n")
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=fora, check=True)


async def test_uso_continuo(store: FactoryStore, repo_remoto: Path, tmp_path: Path) -> None:
    inicio = time.monotonic()
    equipe = Equipe()

    # --- SPEC-001: duas tarefas em paralelo, gate falha uma vez, merge
    orq1 = equipe.montar(store)
    demanda(orq1, "Demanda A: parser")
    await ate(lambda: store.obter_spec("SPEC-001").status is StatusSpec.ARQUIVADA)
    assert equipe.gate_falhou == 1

    # --- base anda entre as specs; SPEC-002 começa dela
    _commit_externo(tmp_path, repo_remoto, "externo1.py")
    demanda(orq1, "Demanda B: exportar")
    await ate(lambda: orq1.supervisor.ocupada(RAFA))  # Rafa pendurou no turno

    # --- watchdog: pedido de status, sem resposta, Rafa travada e a Sofia avisada
    agora = datetime.now().astimezone()
    limite = store.carregar_fabrica().timeout_turno_s
    await orq1.supervisor.verificar_turnos(agora + timedelta(seconds=limite + 1))
    await orq1.supervisor.verificar_turnos(agora + timedelta(seconds=2 * limite + 3))
    assert orq1.supervisor.travada(RAFA)

    # --- Sofia passa a SPEC-002/T-01 ao Diego, que morre no meio do turno; a fábrica "cai" (kill -9)
    await ate(lambda: equipe.diego_no_meio and orq1.supervisor.ocupada(DIEGO))
    assert store.obter_tarefa("SPEC-002", "T-01").status is StatusTarefa.DOING
    await orq1.parar()
    _commit_externo(tmp_path, repo_remoto, "externo2.py")

    # --- reinício: Diego retoma a SPEC-002/T-01; Rafa continua travada até o dono retomá-la
    equipe.diego_trava = False
    equipe.rafa_trava = False
    orq2 = equipe.montar(store)
    orq2.agendador.retomar_apos_reinicio()
    await ate(lambda: store.obter_tarefa("SPEC-002", "T-01").status is StatusTarefa.DONE)
    assert orq2.supervisor.travada(RAFA)
    await orq2.supervisor.retomar_persona(RAFA)
    await ate(lambda: store.obter_spec("SPEC-002").status is StatusSpec.ARQUIVADA)
    await orq2.parar()

    log = _git(repo_remoto, "log", "--format=%s", "main").splitlines()
    assert log[:2] == ["T-02: JSON", "T-01: CSV"] and {"T-01: Ler", "T-02: Validar"} <= set(log)
    arquivos = set(_git(repo_remoto, "ls-tree", "--name-only", "main").split())
    assert {"ler.py", "validar.py", "csv.py", "json_.py", "externo1.py", "externo2.py"} <= arquivos
    assert "quebrado.txt" not in arquivos
    assert len(list((store.runtime / "gates").rglob("*.log"))) >= 7
    assert time.monotonic() - inicio < 60
