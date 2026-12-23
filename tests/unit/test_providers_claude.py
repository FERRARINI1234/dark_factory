from __future__ import annotations

import json
from pathlib import Path

from dark_factory.providers import claude
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.claude import ClaudeAdapter
from tests.support.sessao import sessao_spec

STREAMS_GRAVADOS = Path(__file__).parent.parent / "fixtures" / "streams"
"""Streams gravados do `claude -p --output-format stream-json`, para traduzir sem chamar o CLI."""


def _eventos_claude(nome: str) -> list[AdapterEvent]:
    custo = 0.0
    saida: list[AdapterEvent] = []
    for linha in (STREAMS_GRAVADOS / nome).read_text().splitlines():
        evs, custo = claude.traduzir(json.loads(linha), custo)
        saida += evs
    return saida


def test_claude_fixture_simples() -> None:
    evs = _eventos_claude("claude_simple.jsonl")
    tipos = [e.tipo for e in evs]
    assert tipos[0] == "sessao" and "texto" in tipos and "uso" in tipos and tipos[-1] == "fim_turno"
    assert evs[0].dados["sessao_id"]
    uso = next(e for e in evs if e.tipo == "uso")
    assert uso.contexto and uso.contexto > 20_000
    assert evs[-1].custo_usd and evs[-1].custo_usd > 0


def test_claude_custo_por_turno_e_delta_do_acumulado() -> None:
    fins = [e for e in _eventos_claude("claude_multiturn.jsonl") if e.tipo == "fim_turno"]
    assert len(fins) == 2
    assert fins[0].custo_usd is not None and fins[1].custo_usd is not None
    assert fins[1].custo_usd < fins[0].custo_usd
    assert fins[1].dados["resultado"] == "42"


def test_claude_argumentos_nova_e_retomada(tmp_path: Path) -> None:
    a = ClaudeAdapter()
    nova = a.argumentos(sessao_spec(tmp_path), "mcp.json")
    assert "--session-id" in nova and "--strict-mcp-config" in nova and "bypassPermissions" in nova
    ret = ClaudeAdapter().argumentos(sessao_spec(tmp_path, retomar_id="abc"), "mcp.json")
    assert ret[ret.index("--resume") + 1] == "abc" and "--session-id" not in ret


def test_claude_recebe_regras_de_negacao(tmp_path: Path) -> None:
    args = ClaudeAdapter().argumentos(sessao_spec(tmp_path, negar_comandos=("git push", "sudo")), "mcp.json")
    negar = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert {"Bash(git push)", "Bash(git push:*)", "Bash(sudo)", "Bash(sudo:*)"} == set(negar)
    assert "--settings" not in ClaudeAdapter().argumentos(sessao_spec(tmp_path), "mcp.json")
