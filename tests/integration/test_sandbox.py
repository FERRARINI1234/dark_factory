from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory.cli import app
from dark_factory.domain.models import NEGAR_PADRAO, Persona, Sandbox
from dark_factory.providers.base import VARIAVEL_PERSONA, AdapterEvent, SessaoSpec, ambiente_da_sessao
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.fake import FakeAdapter
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena
from tests.support.sessao import sessao_spec


def test_claude_recebe_regras_de_negacao(tmp_path: Path) -> None:
    args = ClaudeAdapter().argumentos(sessao_spec(tmp_path, negar_comandos=("git push", "sudo")), "mcp.json")
    negar = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert {"Bash(git push)", "Bash(git push:*)", "Bash(sudo)", "Bash(sudo:*)"} == set(negar)
    assert "--settings" not in ClaudeAdapter().argumentos(sessao_spec(tmp_path), "mcp.json")


def test_cursor_escreve_cli_json_com_negacoes(tmp_path: Path) -> None:
    CursorAdapter()._escrever_mcp(sessao_spec(tmp_path, negar_comandos=("git push",)))
    cli = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())
    assert cli["permissions"]["deny"] == ["Shell(git push)"]


def test_ambiente_marca_a_persona(tmp_path: Path) -> None:
    assert ambiente_da_sessao(sessao_spec(tmp_path))[VARIAVEL_PERSONA] == "u1"


@pytest.mark.parametrize("comando", [["serve"], ["init"], ["factory", "new", "x", "--nome", "a", "--repo", "b"]])
def test_cli_recusa_dentro_da_persona(comando: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    r = CliRunner().invoke(app, comando)
    assert r.exit_code == 2 and "dentro da sessão de uma persona" in r.output


def test_cli_lista_fabricas_dentro_da_persona(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DARK_FACTORY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    assert CliRunner().invoke(app, ["factory", "list"]).exit_code == 0


async def test_sessao_recebe_o_sandbox_commitado(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    store = fabrica
    assert store.carregar_fabrica().sandbox.negar == NEGAR_PADRAO
    store.salvar_fabrica(replace(store.carregar_fabrica(), sandbox=Sandbox(("rm",))))
    store.commit("sandbox")
    recebidas: list[SessaoSpec] = []

    async def diego(orq: object, eu: Persona, msg: str) -> list[AdapterEvent]:
        return []

    cena = montar_cena(store, {"Diego": diego})
    original = FakeAdapter.start

    async def start(self: FakeAdapter, spec: SessaoSpec, primeira_mensagem: str) -> None:
        recebidas.append(spec)
        await original(self, spec, primeira_mensagem)

    FakeAdapter.start = start  # type: ignore[method-assign]
    try:
        await cena.orq.supervisor.enviar(DIEGO, "oi")
        await cena.esperar_quieto()
    finally:
        FakeAdapter.start = original  # type: ignore[method-assign]
    assert recebidas[0].negar_comandos == ("rm",)
    assert cena.sessoes
