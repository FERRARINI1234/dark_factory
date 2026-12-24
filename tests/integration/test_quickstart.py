"""Primeira execução: `quickstart` detecta o gate pela linguagem, pergunta o mínimo e cria a fábrica."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin.modelos import carregar_modelo
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.projetos import repo_alvo, sem_clis_de_provedor


@pytest.fixture(autouse=True)
def sem_clis(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    sem_clis_de_provedor(monkeypatch, home)


def _repo(tmp_path: Path, arquivo: str) -> Path:
    return repo_alvo(tmp_path / f"alvo-{arquivo.replace('.', '-')}", arquivo)


@pytest.mark.parametrize(
    ("arquivo", "gate"),
    [
        ("pyproject.toml", "uv run pytest -q"),
        ("package.json", "npm test"),
        ("go.mod", "go test ./..."),
        ("Cargo.toml", "cargo test"),
    ],
)
def test_interativo_detecta_o_gate_de_cada_linguagem(tmp_path: Path, arquivo: str, gate: str) -> None:
    repo = _repo(tmp_path, arquivo)
    pasta = tmp_path / "fab"
    # repo, nome, pasta, modelo, gate (aceita o detectado), teto, isolamento, conectar, demanda de exemplo
    entradas = f"{repo}\nAlfa\n{pasta}\nbugfix\n\n15\nregras\nnenhum\ny\n"

    r = CliRunner().invoke(app, ["quickstart"], input=entradas)

    assert r.exit_code == 0, r.output
    assert f"[{gate}]" in r.output
    f = FactoryStore(pasta).carregar_fabrica()
    assert f.nome == "Alfa" and f.gates is not None and f.gates.comando == gate
    assert f.teto_gasto_usd == 15 and f.isolamento == "regras"
    assert {p.nome for p in FactoryStore(pasta).listar_personas()} >= {"Supervisor", "Revisor"}
    assert len(FactoryStore(pasta).listar_personas()) == len(carregar_modelo("bugfix").personas)
    assert len(list((pasta / "demandas" / "entrada").glob("*.md"))) == 1


def test_nao_interativo_com_sim_usa_os_padroes(tmp_path: Path, home: Path) -> None:
    repo = _repo(tmp_path, "pyproject.toml")
    r = CliRunner().invoke(app, ["quickstart", "--repo", str(repo), "--sim", "--sem-demanda-exemplo"])

    assert r.exit_code == 0, r.output
    pasta = home / "fabricas" / "alvo-pyproject-toml"
    f = FactoryStore(pasta).carregar_fabrica()
    assert f.gates is not None and f.gates.comando == "uv run pytest -q"
    assert f.teto_gasto_usd == 20 and f.isolamento == "regras"
    assert not list((pasta / "demandas" / "entrada").glob("*.md"))
    assert f"dark-factory serve -f {pasta}" in r.output


def test_detectar_em_json_nao_cria_nada(tmp_path: Path, home: Path) -> None:
    repo = _repo(tmp_path, "package.json")
    r = CliRunner().invoke(app, ["quickstart", "--detectar", "--json", "--repo", str(repo)])

    assert r.exit_code == 0, r.output
    dados = json.loads(r.output)
    assert dados["gates"] == ["npm test", "pnpm test"]
    assert dados["clis"] == {"claude": None, "cursor": None, "opencode": None, "gh": None}
    assert {m["nome"] for m in dados["modelos_de_equipe"]} == {"feature", "bugfix", "refatoracao"}
    assert dados["padroes"]["conectar"] == "nenhum" and dados["padroes"]["gate"] == "npm test"
    assert not (home / "fabricas").exists()


def test_conectar_invalido_recusa_antes_de_criar(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "go.mod")
    r = CliRunner().invoke(app, ["quickstart", "--repo", str(repo), "--sim", "--conectar", "vim"])
    assert r.exit_code == 1 and "claude, cursor ou nenhum" in r.output
