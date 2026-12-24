from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from dark_factory.providers.base import (
    AdapterEvent,
    FilaDeEventos,
    SessaoSpec,
    encerrar_processo,
    iniciar_processo,
    ler_ndjson,
)
from dark_factory.providers.isolamento import Fronteira, Nivel


def traduzir(evento: dict[str, Any], custo_acumulado: float) -> tuple[list[AdapterEvent], float]:
    """Converte um evento stream-json do Claude Code em eventos normalizados.
    `total_cost_usd` do result é acumulado no processo; devolvemos o delta do turno."""
    tipo = evento.get("type")
    if tipo == "system" and evento.get("subtype") == "init":
        return [
            AdapterEvent("sessao", {"sessao_id": evento.get("session_id"), "modelo": evento.get("model")})
        ], custo_acumulado
    if tipo == "assistant":
        msg = evento.get("message") or {}
        saida: list[AdapterEvent] = []
        for bloco in msg.get("content") or []:
            if bloco.get("type") == "text" and bloco.get("text"):
                saida.append(AdapterEvent("texto", {"texto": bloco["text"]}))
            elif bloco.get("type") == "tool_use":
                saida.append(AdapterEvent("ferramenta", {"nome": bloco.get("name"), "entrada": bloco.get("input")}))
        uso = msg.get("usage") or {}
        if uso:
            cache = int(uso.get("cache_read_input_tokens", 0)) + int(uso.get("cache_creation_input_tokens", 0))
            entrada = int(uso.get("input_tokens", 0))
            saida.append(
                AdapterEvent(
                    "uso",
                    tokens_in=entrada,
                    tokens_out=int(uso.get("output_tokens", 0)),
                    tokens_cache=cache,
                    contexto=entrada + cache,
                )
            )
        return saida, custo_acumulado
    if tipo == "result":
        total = float(evento.get("total_cost_usd") or 0.0)
        delta = max(total - custo_acumulado, 0.0)
        dados = {
            "resultado": evento.get("result"),
            "erro": bool(evento.get("is_error")),
            "sessao_id": evento.get("session_id"),
        }
        return [AdapterEvent("fim_turno", dados, custo_usd=delta)], max(total, custo_acumulado)
    return [], custo_acumulado


class ClaudeAdapter:
    """Processo `claude -p` vivo, recebendo mensagens pelo stdin em stream-json."""

    nome = "claude"

    def __init__(self, binario: str = "claude") -> None:
        self.binario = binario
        self._proc: asyncio.subprocess.Process | None = None
        self._spec: SessaoSpec | None = None
        self._sessao_id: str | None = None
        self._fila = FilaDeEventos()
        self._leitor: asyncio.Task[None] | None = None
        self._parando = False

    @property
    def sessao_id(self) -> str | None:
        return self._sessao_id

    def argumentos(self, spec: SessaoSpec, mcp_config: str) -> list[str]:
        args = [
            self.binario,
            "-p",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            spec.modelo,
            "--append-system-prompt-file",
            str(spec.contexto_md),
            "--mcp-config",
            mcp_config,
            "--strict-mcp-config",
            "--permission-mode",
            "bypassPermissions",
        ]
        settings = (spec.fronteira or Fronteira(Nivel.NENHUM, spec.cwd, spec.dir_runtime, ())).settings_claude(
            spec.negar_comandos
        )
        if settings != {"permissions": {"deny": []}}:
            args += ["--settings", json.dumps(settings)]
        if spec.retomar_id:
            args += ["--resume", spec.retomar_id]
        else:
            self._sessao_id = str(uuid.uuid4())
            args += ["--session-id", self._sessao_id]
        return args

    def _escrever_mcp(self, spec: SessaoSpec) -> str:
        spec.dir_runtime.mkdir(parents=True, exist_ok=True)
        caminho = spec.dir_runtime / "mcp.json"
        caminho.write_text(json.dumps({"mcpServers": spec.mcp_servers}, indent=2), encoding="utf-8")
        caminho.chmod(0o600)
        return str(caminho)

    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None:
        self._spec = spec
        if spec.retomar_id:
            self._sessao_id = spec.retomar_id
        self._proc = await iniciar_processo(
            spec,
            *self.argumentos(spec, self._escrever_mcp(spec)),
            cwd=spec.cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._leitor = asyncio.create_task(self._ler(self._proc))
        await self.send(primeira_mensagem)

    async def _ler(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        custo = 0.0
        async for bruto in ler_ndjson(proc.stdout):
            eventos, custo = traduzir(bruto, custo)
            for ev in eventos:
                if ev.tipo == "sessao" and ev.dados.get("sessao_id"):
                    self._sessao_id = ev.dados["sessao_id"]
                self._fila.publicar(ev)
        codigo = await proc.wait()
        if not self._parando and codigo != 0:
            erro = (await proc.stderr.read()).decode(errors="replace")[-2000:] if proc.stderr else ""
            self._fila.publicar(AdapterEvent("erro", {"codigo": codigo, "stderr": erro}))
        if not self._parando:
            self._fila.publicar(AdapterEvent("encerrada", {"codigo": codigo, "inesperada": True}))

    async def send(self, mensagem: str) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.returncode is not None:
            raise RuntimeError("sessão Claude não está ativa")
        linha = json.dumps({"type": "user", "message": {"role": "user", "content": mensagem}}, ensure_ascii=False)
        self._proc.stdin.write((linha + "\n").encode())
        await self._proc.stdin.drain()

    async def interrupt(self, mensagem: str) -> None:
        assert self._spec is not None
        self._parando = True
        await encerrar_processo(self._proc)
        if self._leitor:
            await self._leitor
        self._parando = False
        await self.start(replace(self._spec, retomar_id=self._sessao_id), mensagem)

    async def stop(self) -> None:
        self._parando = True
        if self._proc and self._proc.stdin and not self._proc.stdin.is_closing():
            self._proc.stdin.close()
        await encerrar_processo(self._proc)
        if self._leitor:
            await self._leitor
        self._fila.encerrar()

    def eventos(self) -> AsyncIterator[AdapterEvent]:
        return self._fila.consumir()
