"""Adaptador do Cursor contra um executável falso que imprime NDJSON: processo, stream e fim inesperado."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dark_factory.providers.cursor import CursorAdapter
from tests.support.sessao import cli_falso, sessao_spec

pytestmark = pytest.mark.posix

FIX = Path(__file__).parent.parent / "fixtures" / "streams"


async def test_turno_completo_traduz_eventos_guarda_sessao_e_proximo_turno_retoma(tmp_path: Path) -> None:
    linhas: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-9", "model": "m"},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "feito"}]}},
        {
            "type": "result",
            "subtype": "success",
            "result": "feito",
            "session_id": "chat-9",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        },
    ]
    a = CursorAdapter(binario=cli_falso(tmp_path, linhas))
    await a.start(sessao_spec(tmp_path), "faça X")
    tipos = []
    async for ev in a.eventos():
        tipos.append(ev.tipo)
        if ev.tipo == "fim_turno":
            break
    await a.stop()
    assert tipos == ["sessao", "texto", "uso", "fim_turno"]
    assert a.sessao_id == "chat-9"
    assert json.loads((tmp_path / "rt" / ".cursor" / "mcp.json").read_text())["mcpServers"]["dark-factory"]
    assert "--resume" in a.argumentos(sessao_spec(tmp_path), "próxima")


async def test_processo_que_morre_sem_result_encerra_a_sessao_como_inesperada(tmp_path: Path) -> None:
    linhas: list[dict[str, object]] = [{"type": "system", "subtype": "init", "session_id": "chat-7", "model": "m"}]
    """Sem `result` o turno não terminou: o supervisor trata como queda e retoma pelo `sessao_id`."""
    a = CursorAdapter(binario=cli_falso(tmp_path, linhas))
    await a.start(sessao_spec(tmp_path), "faça X")
    eventos = []
    async for ev in a.eventos():
        eventos.append(ev)
        if ev.tipo == "encerrada":
            break
    await a.stop()
    assert eventos[-1].dados["inesperada"] is True and a.sessao_id == "chat-7"
