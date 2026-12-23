from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dark_factory.domain.models import Persona, StatusSpec
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.host_svc import escolher_host
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.spec_flow import FluxoDeSpec
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore
from tests.fakes import commitar, fabrica_com_equipe
from tests.integration.test_orquestrador import demanda, esperar_quieto

USO = [AdapterEvent("uso", tokens_in=10, tokens_out=5, contexto=1000)]


def _pasta(texto: str) -> Path:
    return Path(texto.split("Trabalhe em: ")[1].split(" (branch")[0])


class Equipe:
    """Roteiros deterministas: Sofia planeja e integra, Diego executa, Otto revisa (pede mudança uma vez)."""

    def __init__(self) -> None:
        self.orq: Orquestrador | None = None
        self.revisoes = 0

    async def sofia(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        assert self.orq
        f = self.orq.ferramentas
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

    async def diego(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        assert self.orq
        f = self.orq.ferramentas
        for tid, arquivo in (("T-01", "ler.py"), ("T-02", "validar.py"), ("T-03", "vazio.py")):
            if f"Faça a {tid}" in msg:
                pasta = _pasta(await f.iniciar_tarefa(eu, "SPEC-001", tid))
                commitar(pasta, arquivo, f"# {tid}\n")
                f.reportar_conclusao(eu, "SPEC-001", tid, f"{arquivo} pronto")
        return USO

    async def otto(self, eu: Persona, msg: str) -> list[AdapterEvent]:
        assert self.orq
        if "Revise o PR" in msg:
            self.revisoes += 1
            if self.revisoes == 1:
                await self.orq.ferramentas.revisar_pr(eu, "SPEC-001", "pedir_mudancas", "Falta tratar arquivo vazio.")
            else:
                await self.orq.ferramentas.revisar_pr(eu, "SPEC-001", "aprovar", "Tudo certo.")
        return USO


@pytest.fixture
async def store(tmp_path: Path, repo_remoto: Path) -> FactoryStore:
    s = fabrica_com_equipe(tmp_path / "fab", repo_remoto)
    await Worktrees(s.raiz).clonar(str(repo_remoto))
    return s


async def test_demanda_ate_pr_mergeado_com_uma_rodada_de_mudancas(store: FactoryStore, repo_remoto: Path) -> None:
    equipe = Equipe()
    roteiros = {"Sofia": equipe.sofia, "Diego": equipe.diego, "Otto": equipe.otto}

    def criar(persona: Persona) -> FakeAdapter:
        async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
            return await roteiros[persona.nome](persona, msg)

        return FakeAdapter(roteiro)

    def fluxo(orq: Orquestrador) -> FluxoDeSpec:
        return FluxoDeSpec(
            orq.store,
            orq.worktrees,
            escolher_host(orq.store.carregar_fabrica()),
            orq.mailbox,
            orq.eventos,
            orq.integracao,
        )

    orq = Orquestrador.montar(store, "http://127.0.0.1:1/mcp", criar, fluxo)
    equipe.orq = orq
    demanda(orq, "Demanda: parser de YAML")
    await esperar_quieto(orq, limite=20)

    spec = store.obter_spec("SPEC-001")
    assert spec.status is StatusSpec.ARQUIVADA
    assert spec.pr.url == "local://pr/1" and spec.pr.status == "mergeado"
    assert equipe.revisoes == 2

    log = subprocess.run(["git", "log", "--format=%s", "main"], cwd=repo_remoto, capture_output=True, text=True).stdout
    assert log.splitlines()[:3] == ["T-03: Tratar arquivo vazio", "T-02: Validar YAML", "T-01: Ler YAML"]
    assert not (store.raiz / "worktrees" / "spec-001").exists()
    await orq.parar()
