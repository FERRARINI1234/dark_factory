"""Adaptador do Claude Code: tradução do stream-json e argumentos da linha de comando."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dark_factory.providers import claude
from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.isolamento import Fronteira, Nivel
from tests.support.sessao import sessao_spec

STREAMS_GRAVADOS = Path(__file__).parent.parent / "fixtures" / "streams"
"""Streams gravados do `claude -p --output-format stream-json`, para traduzir sem chamar o CLI."""


def _traduzir_gravado(nome: str) -> list[AdapterEvent]:
    custo = 0.0
    saida: list[AdapterEvent] = []
    for linha in (STREAMS_GRAVADOS / nome).read_text().splitlines():
        evs, custo = claude.traduzir(json.loads(linha), custo)
        saida += evs
    return saida


def test_turno_gravado_vira_sessao_texto_uso_e_fim_de_turno_com_custo() -> None:
    evs = _traduzir_gravado("claude_simple.jsonl")
    tipos = [e.tipo for e in evs]
    assert tipos[0] == "sessao" and "texto" in tipos and "uso" in tipos and tipos[-1] == "fim_turno"
    assert evs[0].dados["sessao_id"]
    uso = next(e for e in evs if e.tipo == "uso")
    assert uso.contexto and uso.contexto > 20_000
    assert evs[-1].custo_usd and evs[-1].custo_usd > 0


def test_custo_de_cada_turno_e_o_delta_do_acumulado_da_sessao() -> None:
    """O `total_cost_usd` do Claude acumula na sessão; o 2º turno custa só a diferença."""
    fins = [e for e in _traduzir_gravado("claude_multiturn.jsonl") if e.tipo == "fim_turno"]
    assert len(fins) == 2
    assert fins[0].custo_usd is not None and fins[1].custo_usd is not None
    assert fins[1].custo_usd < fins[0].custo_usd
    assert fins[1].dados["resultado"] == "42"


def test_sessao_nova_fixa_o_id_e_isola_o_mcp(tmp_path: Path) -> None:
    nova = ClaudeAdapter().argumentos(sessao_spec(tmp_path), "mcp.json")
    assert "--session-id" in nova and "--strict-mcp-config" in nova and "bypassPermissions" in nova


def test_sessao_retomada_usa_resume_em_vez_de_session_id(tmp_path: Path) -> None:
    ret = ClaudeAdapter().argumentos(sessao_spec(tmp_path, retomar_id="abc"), "mcp.json")
    assert ret[ret.index("--resume") + 1] == "abc" and "--session-id" not in ret


def test_comandos_negados_viram_regras_deny_do_bash_com_e_sem_argumentos(tmp_path: Path) -> None:
    args = ClaudeAdapter().argumentos(sessao_spec(tmp_path, negar_comandos=("git push", "sudo")), "mcp.json")
    negar = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
    assert {"Bash(git push)", "Bash(git push:*)", "Bash(sudo)", "Bash(sudo:*)"} == set(negar)


def test_sem_comandos_negados_nao_passa_settings(tmp_path: Path) -> None:
    assert "--settings" not in ClaudeAdapter().argumentos(sessao_spec(tmp_path), "mcp.json")


def test_fronteira_ativa_vira_settings_com_leitura_presa_ao_worktree(tmp_path: Path) -> None:
    limites = Fronteira(Nivel.REGRAS, tmp_path, tmp_path / "tmp", (tmp_path / "segredo",))
    args = ClaudeAdapter().argumentos(replace(sessao_spec(tmp_path), fronteira=limites), "mcp.json")
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["permissions"]["blockReadsOutsideWorkingDirectories"] is True
    assert f"Read(/{tmp_path / 'segredo'}/**)" in settings["permissions"]["deny"]
