"""Adaptador do Cursor (`cursor-agent`): tradução do stream e arquivos de configuração da sessão."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dark_factory.providers.cursor import CursorAdapter, traduzir
from dark_factory.providers.isolamento import Fronteira, Nivel
from tests.support.sessao import sessao_spec

CHAMADA_SHELL = {"type": "tool_call", "subtype": "started", "tool_call": {"shellToolCall": {"args": {"command": "ls"}}}}


def test_result_vira_fim_de_turno_sem_custo_e_com_o_chat_id() -> None:
    """O Cursor não informa custo; quem estima é a telemetria, pelos tokens."""
    evs = traduzir({"type": "result", "result": "ok", "chatId": "c1"})
    assert evs[-1].tipo == "fim_turno" and evs[-1].custo_usd is None and evs[-1].dados["sessao_id"] == "c1"


def test_chamada_de_shell_vira_ferramenta_shell() -> None:
    assert [(e.tipo, e.dados["nome"]) for e in traduzir(CHAMADA_SHELL)] == [("ferramenta", "shell")]


def test_fim_de_chamada_de_ferramenta_nao_gera_evento() -> None:
    assert traduzir({**CHAMADA_SHELL, "subtype": "completed"}) == []


def test_chamada_mcp_leva_o_nome_da_ferramenta_com_prefixo_mcp() -> None:
    mcp = {
        "type": "tool_call",
        "subtype": "started",
        "tool_call": {"mcpToolCall": {"args": {"toolName": "iniciar_tarefa"}}},
    }
    assert traduzir(mcp)[0].dados["nome"] == "mcp:iniciar_tarefa"


def test_uso_soma_leitura_e_escrita_de_cache_e_nao_informa_contexto() -> None:
    uso = {
        "type": "result",
        "usage": {"inputTokens": 174, "outputTokens": 38, "cacheReadTokens": 13824, "cacheWriteTokens": 2},
    }
    evento = traduzir(uso)[0]
    assert evento.contexto is None and evento.tokens_cache == 13824 + 2


def test_comandos_negados_vao_para_o_cli_json_da_sessao(tmp_path: Path) -> None:
    CursorAdapter()._escrever_mcp(sessao_spec(tmp_path, negar_comandos=("git push",)))
    cli = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())
    assert cli["permissions"]["deny"] == ["Shell(git push)"]


def test_fronteira_vai_para_o_cli_json_e_o_sandbox_so_no_nivel_sandbox(tmp_path: Path) -> None:
    regras = replace(sessao_spec(tmp_path), fronteira=Fronteira(Nivel.REGRAS, tmp_path, tmp_path, (tmp_path / "x",)))
    CursorAdapter()._escrever_mcp(regras)
    deny = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())["permissions"]["deny"]
    assert f"Read({tmp_path / 'x'}/**)" in deny and f"Write({tmp_path / 'x'}/**)" in deny
    assert "--sandbox" not in CursorAdapter().argumentos(regras, "oi")
    sandbox = replace(regras, fronteira=Fronteira(Nivel.SANDBOX, tmp_path, tmp_path, ()))
    args = CursorAdapter().argumentos(sandbox, "oi")
    assert args[args.index("--sandbox") + 1] == "enabled"
