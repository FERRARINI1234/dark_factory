"""FakeAdapter: o dublê de provedor que roda um roteiro em vez de um LLM."""

from __future__ import annotations

from pathlib import Path

from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.fake import FakeAdapter
from tests.support.sessao import sessao_spec


async def test_cada_mensagem_roda_o_roteiro_e_publica_os_eventos_do_turno(tmp_path: Path) -> None:
    async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("texto", {"texto": f"eco: {msg}"})]

    a = FakeAdapter(roteiro)
    await a.start(sessao_spec(tmp_path), "oi")
    textos = []
    async for ev in a.eventos():
        if ev.tipo == "texto":
            textos.append(ev.dados["texto"])
        if ev.tipo == "fim_turno":
            break
    await a.stop()
    assert textos == ["eco: oi"]


async def test_excecao_no_roteiro_vira_evento_de_erro_com_o_repr(tmp_path: Path) -> None:
    async def roteiro(spec: SessaoSpec, msg: str) -> list[AdapterEvent]:
        raise RuntimeError("roteiro quebrado")

    a = FakeAdapter(roteiro)
    await a.start(sessao_spec(tmp_path), "oi")
    erros = []
    async for ev in a.eventos():
        if ev.tipo == "erro":
            erros.append(ev.dados["stderr"])
        if ev.tipo == "fim_turno":
            break
    await a.stop()
    assert erros == ["RuntimeError('roteiro quebrado')"]
