from __future__ import annotations

import json
from pathlib import Path

from dark_factory.providers import cursor
from dark_factory.providers.cursor import CursorAdapter
from tests.support.sessao import sessao_spec


def test_cursor_traduz_sem_custo() -> None:
    evs = cursor.traduzir({"type": "result", "result": "ok", "chatId": "c1"})
    assert evs[-1].tipo == "fim_turno" and evs[-1].custo_usd is None and evs[-1].dados["sessao_id"] == "c1"


def test_cursor_nomeia_ferramentas_do_payload_real() -> None:
    from dark_factory.providers.cursor import traduzir

    inicio = {"type": "tool_call", "subtype": "started", "tool_call": {"shellToolCall": {"args": {"command": "ls"}}}}
    fim = {**inicio, "subtype": "completed"}
    mcp = {
        "type": "tool_call",
        "subtype": "started",
        "tool_call": {"mcpToolCall": {"args": {"toolName": "iniciar_tarefa"}}},
    }
    assert [(e.tipo, e.dados["nome"]) for e in traduzir(inicio)] == [("ferramenta", "shell")]
    assert traduzir(fim) == []
    assert traduzir(mcp)[0].dados["nome"] == "mcp:iniciar_tarefa"
    uso = {
        "type": "result",
        "usage": {"inputTokens": 174, "outputTokens": 38, "cacheReadTokens": 13824, "cacheWriteTokens": 2},
    }
    assert traduzir(uso)[0].contexto is None and traduzir(uso)[0].tokens_cache == 13824 + 2


def test_cursor_escreve_cli_json_com_negacoes(tmp_path: Path) -> None:
    CursorAdapter()._escrever_mcp(sessao_spec(tmp_path, negar_comandos=("git push",)))
    cli = json.loads((tmp_path / "rt" / ".cursor" / "cli.json").read_text())
    assert cli["permissions"]["deny"] == ["Shell(git push)"]
