"""Demanda de qualquer lugar: para qual fábrica vai, projeto novo do zero e issue que o PR fecha."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.host_svc.base import Issue, issue_citada
from dark_factory.orchestrator.intake import Intake
from dark_factory.store.factory_store import FactoryStore
from tests.support.bancada import Bancada
from tests.support.dubles import HostFalso
from tests.support.projetos import fabrica_quickstart, sem_clis_de_provedor


@pytest.fixture(autouse=True)
def sem_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    sem_clis_de_provedor(monkeypatch, home)


def _fabrica(tmp_path: Path, nome: str) -> FactoryStore:
    return asyncio.run(fabrica_quickstart(tmp_path, nome))


def _demandas(store: FactoryStore) -> list[str]:
    return [p.read_text() for p in sorted((store.raiz / "demandas" / "entrada").glob("*.md"))]


@pytest.fixture
def demandar(monkeypatch: pytest.MonkeyPatch) -> Callable[..., str]:
    """`dark-factory demanda ARGS` rodado de dentro de `pasta`; devolve a saída."""

    def _demandar(pasta: Path, *args: str, entrada: str | None = None) -> str:
        monkeypatch.chdir(pasta)
        r = CliRunner().invoke(app, ["demanda", *args], input=entrada)
        assert r.exit_code == 0, r.output
        return r.output

    return _demandar


def test_vai_para_a_unica_fabrica_quando_so_ha_uma(tmp_path: Path, demandar: Callable[..., str]) -> None:
    alfa = _fabrica(tmp_path, "Alfa")
    saida = demandar(tmp_path, "Adicionar exportação em CSV")
    assert "fábrica Alfa" in saida and "Adicionar exportação em CSV" in _demandas(alfa)[0]


def test_vai_para_a_fabrica_citada_no_texto(tmp_path: Path, demandar: Callable[..., str]) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    demandar(tmp_path, "No Beta, corrigir o login")
    assert len(_demandas(beta)) == 1 and not _demandas(alfa)


def test_vai_para_a_fabrica_do_repositorio_ou_da_pasta_atual(tmp_path: Path, demandar: Callable[..., str]) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    demandar(tmp_path / "alvo-alfa", "Corrigir o cálculo do frete")
    demandar(beta.raiz, "Melhorar as mensagens de erro")
    assert len(_demandas(alfa)) == 1 and len(_demandas(beta)) == 1


def test_de_dentro_do_worktree_de_uma_persona_vai_para_a_fabrica_dona(
    tmp_path: Path, demandar: Callable[..., str]
) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    worktree = alfa.raiz / "worktrees" / "diego-1" / "spec-001"
    worktree.mkdir(parents=True)
    demandar(worktree, "Ajustar o layout do relatório")
    assert len(_demandas(alfa)) == 1 and not _demandas(beta)


def test_a_fabrica_citada_vence_a_pasta_atual(tmp_path: Path, demandar: Callable[..., str]) -> None:
    alfa, beta = _fabrica(tmp_path, "Alfa"), _fabrica(tmp_path, "Beta")
    demandar(alfa.raiz, "No Beta, corrigir o login")
    assert len(_demandas(beta)) == 1 and not _demandas(alfa)


def test_na_duvida_pergunta_listando_as_fabricas(tmp_path: Path, demandar: Callable[..., str]) -> None:
    _fabrica(tmp_path, "Alfa")
    beta = _fabrica(tmp_path, "Beta")
    saida = demandar(tmp_path, "Revisar o README", entrada="2\n")
    assert "1. Alfa" in saida and "2. Beta" in saida and len(_demandas(beta)) == 1


def test_projeto_novo_cria_o_repositorio_a_fabrica_e_a_demanda(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, demandar: Callable[..., str]
) -> None:
    pasta = tmp_path / "loja"
    for papel in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{papel}_NAME", "t")
        monkeypatch.setenv(f"GIT_{papel}_EMAIL", "t@t")
    saida = demandar(
        tmp_path, "Criar uma tela de cadastro de produtos", "--novo-projeto", "Loja", "--pasta-projeto", str(pasta)
    )

    log = subprocess.run(["git", "-C", str(pasta), "log", "--format=%s"], capture_output=True, text=True).stdout
    assert log.strip() == "chore: inicia o repositório" and (pasta / ".gitignore").exists()
    fabrica = FactoryStore(home / "fabricas" / "loja")
    assert fabrica.carregar_fabrica().repo_alvo == str(pasta)
    assert "Criar uma tela de cadastro de produtos" in _demandas(fabrica)[0]
    assert "dark-factory serve -f" in saida


def test_issue_citada_entra_na_demanda_com_o_texto_e_o_link(
    tmp_path: Path, demandar: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    alfa = _fabrica(tmp_path, "Alfa")
    issue = Issue("12", "Login falha com e-mail em maiúsculas", "Passos: ...", "https://github.com/o/r/issues/12")
    monkeypatch.setattr("dark_factory.host_svc.escolher_host", lambda _f: HostFalso(issues={"12": issue}))

    saida = demandar(tmp_path, "#12")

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
