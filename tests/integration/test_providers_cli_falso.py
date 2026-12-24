"""Adaptador do Cursor contra um executável falso que imprime NDJSON: processo, stream e fim inesperado."""

from __future__ import annotations

import asyncio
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


async def test_cli_que_escreve_muito_no_stderr_nao_trava_o_turno(tmp_path: Path) -> None:
    linhas: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-1", "model": "m"},
        {"type": "result", "subtype": "success", "result": "ok", "session_id": "chat-1", "usage": {}},
    ]
    barulho = "import sys\nsys.stderr.write('x' * 300_000)\nsys.stderr.flush()"
    a = CursorAdapter(binario=cli_falso(tmp_path, linhas, antes=barulho))
    await a.start(sessao_spec(tmp_path), "faça X")
    tipos = []
    async with asyncio.timeout(10):
        async for ev in a.eventos():
            tipos.append(ev.tipo)
            if ev.tipo == "fim_turno":
                break
    await a.stop()
    assert "fim_turno" in tipos


async def test_binario_que_nao_existe_vira_erro_e_encerra_a_sessao(tmp_path: Path) -> None:
    a = CursorAdapter(binario=str(tmp_path / "nao-existe"))
    await a.start(sessao_spec(tmp_path), "faça X")
    tipos = []
    async with asyncio.timeout(10):
        async for ev in a.eventos():
            tipos.append(ev.tipo)
            if ev.tipo == "encerrada":
                break
    await a.stop()
    assert tipos == ["erro", "encerrada"]


async def test_mensagens_durante_o_turno_viram_um_turno_seguinte_com_elas_juntas(tmp_path: Path) -> None:
    argv = tmp_path / "argv.jsonl"
    linhas: list[dict[str, object]] = [
        {"type": "system", "subtype": "init", "session_id": "chat-2", "model": "m"},
        {"type": "result", "subtype": "success", "result": "ok", "session_id": "chat-2", "usage": {}},
    ]
    grava = f"import json, sys, time\nopen({str(argv)!r}, 'a').write(json.dumps(sys.argv) + '\\n')\ntime.sleep(0.3)"
    a = CursorAdapter(binario=cli_falso(tmp_path, linhas, antes=grava))
    await a.start(sessao_spec(tmp_path), "primeira")
    await a.send("m1")
    await a.send("m2")
    fins = 0
    async with asyncio.timeout(10):
        async for ev in a.eventos():
            fins += ev.tipo == "fim_turno"
            if fins == 2:
                break
    await a.stop()
    chamadas = [json.loads(linha) for linha in argv.read_text().splitlines()]
    assert len(chamadas) == 2
    assert chamadas[1][-1] == "m1\n\nm2" and chamadas[1][-2] == "--" and "chat-2" in chamadas[1]
