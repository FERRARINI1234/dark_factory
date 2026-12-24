from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from dark_factory.isolamento import Fronteira, Nivel
from dark_factory.providers.base import (
    AdapterEvent,
    FilaDeEventos,
    SessaoSpec,
    encerrar_processo,
    iniciar_processo,
    ler_ndjson,
)

_CHAVES_SESSAO = ("session_id", "sessionId", "chat_id", "chatId")


def _sessao(evento: dict[str, Any]) -> str | None:
    for chave in _CHAVES_SESSAO:
        if evento.get(chave):
            return str(evento[chave])
    return None


def _tokens(uso: dict[str, Any]) -> tuple[int, int, int]:
    entrada = int(uso.get("input_tokens", uso.get("inputTokens", 0)) or 0)
    saida = int(uso.get("output_tokens", uso.get("outputTokens", 0)) or 0)
    cache = int(uso.get("cache_read_input_tokens", uso.get("cacheReadTokens", 0)) or 0)
    cache += int(uso.get("cache_creation_input_tokens", uso.get("cacheWriteTokens", 0)) or 0)
    return entrada, saida, cache


def _ferramenta(chamada: dict[str, Any]) -> tuple[str, Any]:
    """{"shellToolCall": {"args": {...}}} -> ("shell", args); MCP traz o nome da ferramenta nos args."""
    for chave, valor in chamada.items():
        if chave.endswith("ToolCall") and isinstance(valor, dict):
            args = valor.get("args") or {}
            nome = chave.removesuffix("ToolCall")
            alvo = args.get("toolName") or args.get("name") if isinstance(args, dict) else None
            return (f"{nome}:{alvo}" if alvo else nome), args
    return "ferramenta", chamada


def traduzir(evento: dict[str, Any]) -> list[AdapterEvent]:
    """Tradução do stream-json do Cursor CLI (system, user, thinking, assistant, tool_call, result).
    O usage do result SOMA todas as chamadas ao modelo do turno (cada passo de ferramenta reenvia o contexto),
    então não mede a janela: o adaptador não informa contexto e o Cursor administra a própria janela. Também não
    há custo em dólar (assinatura): o orquestrador estima pelos preços do FACTORY.md, ou registra 0."""
    tipo = evento.get("type")
    if tipo == "system":
        return [AdapterEvent("sessao", {"sessao_id": _sessao(evento), "modelo": evento.get("model")})]
    if tipo == "assistant":
        msg = evento.get("message") or {}
        conteudo = msg.get("content")
        textos = (
            [conteudo]
            if isinstance(conteudo, str)
            else [b.get("text", "") for b in conteudo or [] if b.get("type") == "text"]
        )
        return [AdapterEvent("texto", {"texto": t}) for t in textos if t]
    if tipo == "tool_call":
        if evento.get("subtype") != "started":
            return []
        nome, args = _ferramenta(evento.get("tool_call") or {})
        return [AdapterEvent("ferramenta", {"nome": nome, "entrada": args})]
    if tipo == "result":
        entrada, saida, cache = _tokens(evento.get("usage") or {})
        custo = evento.get("total_cost_usd")
        eventos = []
        if entrada or saida or cache:
            eventos.append(AdapterEvent("uso", tokens_in=entrada, tokens_out=saida, tokens_cache=cache))
        dados = {"resultado": evento.get("result"), "erro": bool(evento.get("is_error")), "sessao_id": _sessao(evento)}
        eventos.append(AdapterEvent("fim_turno", dados, custo_usd=float(custo) if custo is not None else None))
        return eventos
    return []


class CursorAdapter:
    """Um processo `agent -p` por turno; a conversa continua com `--resume <chatId>`.
    O workspace do Cursor é a pasta da sessão em .runtime (com o próprio .cursor/mcp.json, para personas em
    paralelo não trocarem tokens); a pasta de worktrees entra com --add-dir."""

    nome = "cursor"

    def __init__(self, binario: str = "agent") -> None:
        self.binario = binario
        self._spec: SessaoSpec | None = None
        self._sessao_id: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._turno: asyncio.Task[None] | None = None
        self._pendentes: list[str] = []
        self._fila = FilaDeEventos()
        self._parando = False

    @property
    def sessao_id(self) -> str | None:
        return self._sessao_id

    def argumentos(self, spec: SessaoSpec, mensagem: str) -> list[str]:
        args = [self.binario, "-p", "--output-format", "stream-json", "--model", spec.modelo]
        args += [
            "--force",
            "--trust",
            "--approve-mcps",
            "--workspace",
            str(spec.dir_runtime),
            "--add-dir",
            str(spec.cwd),
        ]
        if spec.fronteira is not None and spec.fronteira.nivel is Nivel.SANDBOX:
            args += ["--sandbox", "enabled"]
        if self._sessao_id:
            args += ["--resume", self._sessao_id]
        return [*args, mensagem]

    def _escrever_mcp(self, spec: SessaoSpec) -> None:
        pasta = spec.dir_runtime / ".cursor"
        pasta.mkdir(parents=True, exist_ok=True)
        arq = pasta / "mcp.json"
        arq.write_text(json.dumps({"mcpServers": spec.mcp_servers}, indent=2), encoding="utf-8")
        arq.chmod(0o600)
        fronteira = spec.fronteira or Fronteira(Nivel.NENHUM, spec.cwd, spec.dir_runtime, ())
        (pasta / "cli.json").write_text(json.dumps(fronteira.regras_cursor(spec.negar_comandos), indent=2))

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None:
        self._spec = spec
        self._sessao_id = spec.retomar_id
        self._escrever_mcp(spec)
        contexto = spec.contexto_md.read_text(encoding="utf-8")
        mensagem = primeira_mensagem if spec.retomar_id else f"{contexto}\n\n---\n\n{primeira_mensagem}"
        self._disparar(mensagem)

    def _disparar(self, mensagem: str) -> None:
        self._turno = asyncio.create_task(self._rodar_turno(mensagem))

    async def _rodar_turno(self, mensagem: str) -> None:
        assert self._spec is not None
        self._proc = await iniciar_processo(
            self._spec,
            *self.argumentos(self._spec, mensagem),
            cwd=self._spec.dir_runtime,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert self._proc.stdout is not None
        terminou = False
        async for bruto in ler_ndjson(self._proc.stdout):
            for ev in traduzir(bruto):
                if ev.dados.get("sessao_id"):
                    self._sessao_id = ev.dados["sessao_id"]
                terminou = terminou or ev.tipo == "fim_turno"
                self._fila.publicar(ev)
        codigo = await self._proc.wait()
        if self._parando:
            return
        if codigo != 0:
            erro = (await self._proc.stderr.read()).decode(errors="replace")[-2000:] if self._proc.stderr else ""
            self._fila.publicar(AdapterEvent("erro", {"codigo": codigo, "stderr": erro}))
        if not terminou:  # o processo do turno morreu sem result: a sessão caiu
            self._pendentes.clear()
            self._fila.publicar(AdapterEvent("encerrada", {"codigo": codigo, "inesperada": True}))
            return
        if self._pendentes:
            self._disparar("\n\n".join(self._pendentes))
            self._pendentes.clear()

    async def send(self, mensagem: str) -> None:
        if self._turno and not self._turno.done():
            self._pendentes.append(mensagem)
        else:
            self._disparar(mensagem)

    async def interrupt(self, mensagem: str) -> None:
        self._parando = True
        await encerrar_processo(self._proc)
        if self._turno:
            await self._turno
        self._parando = False
        self._disparar(mensagem)

    async def stop(self) -> None:
        self._parando = True
        await encerrar_processo(self._proc)
        if self._turno:
            await self._turno
        self._fila.encerrar()

    def eventos(self) -> AsyncIterator[AdapterEvent]:
        return self._fila.consumir()
