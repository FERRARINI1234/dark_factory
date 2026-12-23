from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from dark_factory.providers import claude, cursor
from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.fake import FakeAdapter

FIX = Path(__file__).parent.parent / "fixtures" / "streams"


def _eventos_claude(nome: str) -> list[AdapterEvent]:
    custo = 0.0
    saida: list[AdapterEvent] = []
    for linha in (FIX / nome).read_text().splitlines():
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


def _spec(tmp_path: Path, **kw: object) -> SessaoSpec:
    ctx = tmp_path / "ctx.md"
    ctx.write_text("contexto")
    return SessaoSpec(
        persona_uuid="u1",
        cwd=tmp_path,
        modelo="m",
        contexto_md=ctx,
        dir_runtime=tmp_path / "rt",
        mcp_servers={"dark-factory": {"type": "http", "url": "http://127.0.0.1:1/mcp/tok"}},
        **kw,  # type: ignore[arg-type]
    )


def test_claude_argumentos_nova_e_retomada(tmp_path: Path) -> None:
    a = ClaudeAdapter()
    nova = a.argumentos(_spec(tmp_path), "mcp.json")
    assert "--session-id" in nova and "--strict-mcp-config" in nova and "bypassPermissions" in nova
    ret = ClaudeAdapter().argumentos(_spec(tmp_path, retomar_id="abc"), "mcp.json")
    assert ret[ret.index("--resume") + 1] == "abc" and "--session-id" not in ret


def _cli_falso(tmp_path: Path, linhas: list[dict[str, object]]) -> str:
    script = tmp_path / "cli_falso.py"
    corpo = "\n".join(f"print({json.dumps(json.dumps(linha))}, flush=True)" for linha in linhas)
    script.write_text(f"#!{os.sys.executable}\nimport sys\n{corpo}\n")  # type: ignore[attr-defined]
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


async def test_cursor_turno_com_cli_falso(tmp_path: Path) -> None:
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
    a = CursorAdapter(binario=_cli_falso(tmp_path, linhas))
    await a.start(_spec(tmp_path), "faça X")
    tipos = []
    async for ev in a.eventos():
        tipos.append(ev.tipo)
        if ev.tipo == "fim_turno":
            break
    await a.stop()
    assert tipos == ["sessao", "texto", "uso", "fim_turno"]
    assert a.sessao_id == "chat-9"
    assert json.loads((tmp_path / "rt" / ".cursor" / "mcp.json").read_text())["mcpServers"]["dark-factory"]
    assert "--resume" in a.argumentos(_spec(tmp_path), "próxima")


async def test_cursor_processo_morre_sem_result_encerra_inesperada(tmp_path: Path) -> None:
    linhas: list[dict[str, object]] = [{"type": "system", "subtype": "init", "session_id": "chat-7", "model": "m"}]
    a = CursorAdapter(binario=_cli_falso(tmp_path, linhas))
    await a.start(_spec(tmp_path), "faça X")
    eventos = []
    async for ev in a.eventos():
        eventos.append(ev)
        if ev.tipo == "encerrada":
            break
    await a.stop()
    assert eventos[-1].dados["inesperada"] is True and a.sessao_id == "chat-7"


def test_cursor_traduz_sem_custo() -> None:
    evs = cursor.traduzir({"type": "result", "result": "ok", "chatId": "c1"})
    assert evs[-1].tipo == "fim_turno" and evs[-1].custo_usd is None and evs[-1].dados["sessao_id"] == "c1"


async def test_fake_roteiro(tmp_path: Path) -> None:
    async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("texto", {"texto": f"eco: {msg}"})]

    a = FakeAdapter(roteiro)
    await a.start(_spec(tmp_path), "oi")
    textos = []
    async for ev in a.eventos():
        if ev.tipo == "texto":
            textos.append(ev.dados["texto"])
        if ev.tipo == "fim_turno":
            break
    await a.stop()
    assert textos == ["eco: oi"]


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
