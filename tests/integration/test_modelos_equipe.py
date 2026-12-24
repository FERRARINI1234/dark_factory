"""Modelos de equipe: cada um gera uma fábrica válida, com hierarquia, papéis e agentes-base resolvidos."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.admin.modelos import aplicar_modelo, carregar_modelo, listar_modelos
from dark_factory.admin.service import GestaoInvalida
from dark_factory.catalog.agents import Catalogo
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import OTTO, SOFIA


def _cli(*args: str) -> str:
    r = CliRunner().invoke(app, list(args))
    assert r.exit_code == 0, r.output
    return r.output


@pytest.fixture
def sem_clis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)


@pytest.mark.parametrize("modelo", ["feature", "bugfix", "refatoracao"])
def test_fabrica_criada_com_o_modelo_tem_equipe_valida_e_o_doctor_nao_acusa(
    modelo: str, tmp_path: Path, repo_remoto: Path, sem_clis: None
) -> None:
    pasta = tmp_path / modelo
    _cli("factory", "new", str(pasta), "--nome", modelo.title(), "--repo", str(repo_remoto), "--modelo", modelo)
    store = FactoryStore(pasta)
    f = store.carregar_fabrica()
    personas = {p.uuid: p for p in store.listar_personas()}
    esperado = carregar_modelo(modelo)

    assert len(personas) == len(esperado.personas)
    assert f.supervisor in personas and personas[f.supervisor].superior is None
    assert f.revisor_pr in personas and personas[f.revisor_pr].superior == f.supervisor
    assert (f.qa in personas) == any(p.get("papel") == "qa" for p in esperado.personas)
    assert all(p.superior in personas for p in personas.values() if p.uuid != f.supervisor)
    catalogo = Catalogo(f)
    for p in personas.values():
        catalogo.resolver(p.agente_base)
    assert f.paralelismo_max == esperado.fabrica["paralelismo_max"]
    doctor = CliRunner().invoke(app, ["doctor"]).output
    assert f"✓ {modelo.title()}: ok" in doctor and f"✗ {modelo.title()}" not in doctor


def test_aplicar_em_fabrica_existente_mantem_os_papeis_ocupados(fabrica_clonada: FactoryStore) -> None:
    antes = {p.uuid for p in fabrica_clonada.listar_personas()}
    contratadas = aplicar_modelo(fabrica_clonada, "feature")

    f = fabrica_clonada.carregar_fabrica()
    assert (f.supervisor, f.revisor_pr) == (SOFIA, OTTO)
    assert {p.funcao for p in contratadas} == {"Desenvolvedora", "Desenvolvedor", "QA", "Bibliotecária"}
    assert all(p.superior == SOFIA for p in contratadas)
    assert f.qa == next(p.uuid for p in contratadas if p.funcao == "QA")
    assert antes < {p.uuid for p in fabrica_clonada.listar_personas()}


def test_modelo_inexistente_e_listagem(tmp_path: Path) -> None:
    with pytest.raises(GestaoInvalida, match="não existe"):
        carregar_modelo("marketing")
    assert [m.nome for m in listar_modelos()] == ["bugfix", "feature", "refatoracao"]
    assert "Bibliotecária" in _cli("factory", "modelos")
