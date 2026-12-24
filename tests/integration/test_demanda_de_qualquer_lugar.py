"""Demanda de qualquer lugar: para qual fábrica vai, projeto novo do zero e issue que o PR fecha."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin import quickstart as qs
from dark_factory.cli import app
from dark_factory.domain.models import PullRequest
from dark_factory.host_svc.base import HostErro, HostPR, Issue, PedidoPR, issue_citada
from dark_factory.orchestrator.intake import Intake
from dark_factory.store.factory_store import FactoryStore
from tests.support.bancada import Bancada


@pytest.fixture(autouse=True)
def sem_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)
    monkeypatch.setattr("dark_factory.admin.quickstart.shutil.which", lambda _: None)
    monkeypatch.setenv("HOME", str(home))


def _repo(pasta: Path) -> Path:
    pasta.mkdir(parents=True)
    (pasta / "pyproject.toml").write_text("x\n")
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "inicio"]):
        subprocess.run(["git", "-C", str(pasta), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)
    return pasta


def _fabrica(tmp_path: Path, nome: str) -> FactoryStore:
    repo = _repo(tmp_path / f"alvo-{nome.lower()}")
    return asyncio.run(qs.executar(qs.Plano(repo=str(repo), nome=nome, pasta=tmp_path / f"fab-{nome.lower()}")))


def _demandas(store: FactoryStore) -> list[str]:
    return [p.read_text() for p in sorted((store.raiz / "demandas" / "entrada").glob("*.md"))]


def _demandar(pasta: Path, *args: str, entrada: str | None = None) -> str:
    antes = Path.cwd()
    os.chdir(pasta)
    try:
        r = CliRunner().invoke(app, ["demanda", *args], input=entrada)
    finally:
        os.chdir(antes)
    assert r.exit_code == 0, r.output
    return r.output


def test_vai_para_a_unica_fabrica_quando_so_ha_uma(tmp_path: Path) -> None:
    alfa = _fabrica(tmp_path, "Alfa")
    saida = _demandar(tmp_path, "Adicionar exportação em CSV")
    assert "fábrica Alfa" in saida and "Adicionar exportação em CSV" in _demandas(alfa)[0]


def test_vai_para_a_fabrica_citada_no_texto(tmp_path: Path) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    _demandar(tmp_path, "No Beta, corrigir o login")
    assert len(_demandas(beta)) == 1 and not _demandas(alfa)


def test_vai_para_a_fabrica_do_repositorio_ou_da_pasta_atual(tmp_path: Path) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    _demandar(tmp_path / "alvo-alfa", "Corrigir o cálculo do frete")
    _demandar(beta.raiz, "Melhorar as mensagens de erro")
    assert len(_demandas(alfa)) == 1 and len(_demandas(beta)) == 1


def test_na_duvida_pergunta_listando_as_fabricas(tmp_path: Path) -> None:
    _fabrica(tmp_path, "Alfa")
    beta = _fabrica(tmp_path, "Beta")
    saida = _demandar(tmp_path, "Revisar o README", entrada="2\n")
    assert "1. Alfa" in saida and "2. Beta" in saida and len(_demandas(beta)) == 1


def test_projeto_novo_cria_o_repositorio_a_fabrica_e_a_demanda(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pasta = tmp_path / "loja"
    for papel in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{papel}_NAME", "t")
        monkeypatch.setenv(f"GIT_{papel}_EMAIL", "t@t")
    saida = _demandar(
        tmp_path, "Criar uma tela de cadastro de produtos", "--novo-projeto", "Loja", "--pasta-projeto", str(pasta)
    )

    log = subprocess.run(["git", "-C", str(pasta), "log", "--format=%s"], capture_output=True, text=True).stdout
    assert log.strip() == "chore: inicia o repositório" and (pasta / ".gitignore").exists()
    fabrica = FactoryStore(home / "fabricas" / "loja")
    assert fabrica.carregar_fabrica().repo_alvo == str(pasta)
    assert "Criar uma tela de cadastro de produtos" in _demandas(fabrica)[0]
    assert "dark-factory serve -f" in saida


def test_issue_citada_entra_na_demanda_com_o_texto_e_o_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    alfa = _fabrica(tmp_path, "Alfa")
    issue = Issue("12", "Login falha com e-mail em maiúsculas", "Passos: ...", "https://github.com/o/r/issues/12")
    monkeypatch.setattr("dark_factory.host_svc.escolher_host", lambda _f: HostFalso(issues={"12": issue}))

    saida = _demandar(tmp_path, "#12")

    demanda = alfa.demandas_pendentes()[0]
    assert demanda.issue == "12" and demanda.titulo == "Login falha com e-mail em maiúsculas"
    assert "https://github.com/o/r/issues/12" in demanda.texto and "Passos: ..." in demanda.texto
    assert "issue 12 vinculada" in saida


@pytest.mark.parametrize(
    ("texto", "numero"),
    [
        ("veja https://github.com/o/r/issues/34 por favor", "34"),
        ("https://dev.azure.com/org/proj/_workitems/edit/567", "567"),
        ("conforme AB#89", "89"),
        ("corrigir #7 hoje", "7"),
        ("cor &#35; e /caminho#3 não são issues", None),
    ],
)
def test_referencias_de_issue_reconhecidas(texto: str, numero: str | None) -> None:
    assert issue_citada(texto) == numero


@dataclass
class HostFalso:
    """Host de PR em memória: devolve issues conhecidas e registra PRs e comentários. Delega o resto ao real."""

    issues: dict[str, Issue] = field(default_factory=dict)
    real: HostPR | None = None
    pedidos: list[PedidoPR] = field(default_factory=list)
    comentarios: list[tuple[str, str]] = field(default_factory=list)
    nome: str = "falso"

    async def ler_issue(self, numero: str) -> Issue:
        if numero not in self.issues:
            raise HostErro(f"issue {numero} não existe")
        return self.issues[numero]

    async def comentar_issue(self, numero: str, texto: str) -> None:
        self.comentarios.append((numero, texto))

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest:
        self.pedidos.append(pedido)
        assert self.real is not None
        return await self.real.abrir_pr(pedido)

    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None:
        assert self.real is not None
        await self.real.registrar_revisao(pr, aprovado, comentarios)

    async def merge(self, pr: PullRequest) -> bool:
        assert self.real is not None
        return await self.real.merge(pr)

    async def estado(self, pr: PullRequest) -> str:
        assert self.real is not None
        return await self.real.estado(pr)


async def test_spec_da_issue_abre_o_pr_que_a_fecha_e_comenta_na_issue(bancada: Bancada) -> None:
    b = bancada
    host = HostFalso(real=b.fluxo.host)
    b.fluxo.host = host
    b.f.criar_spec(b.sofia, "Login", "demanda", "objetivo", "pronto", issue="#12")
    s = b.store.listar_specs()[-1].id
    assert b.store.obter_spec(s).issue == "12"

    await b.executar(s, b.tarefa(s, "A"), "a.py", "a = 1\n")

    assert [p.issue for p in host.pedidos] == ["12"]
    assert host.comentarios and host.comentarios[0][0] == "12" and s in host.comentarios[0][1]


def test_intake_pede_ao_supervisor_que_passe_a_issue_ao_criar_spec(bancada: Bancada) -> None:
    from dark_factory.admin.service import AdminService

    AdminService(bancada.store).registrar_demanda("Login", "falha", origem="cli", issue="12")
    Intake(bancada.store, bancada.correio).entregar_pendentes()
    assert 'issue="12"' in bancada.correio.mensagens[-1].texto
