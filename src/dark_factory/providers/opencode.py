"""Adaptador do OpenCode (`opencode run --format json`), validado com a 1.17.7 (docs/ISOLATION.md).

Um processo por turno; a conversa continua com `--session <id>`. A configuração da sessão (MCPs, regras de
permissão e o contexto da persona como `instructions`) vai num opencode.json próprio na pasta da sessão,
apontado por OPENCODE_CONFIG. O modelo segue o formato do OpenCode, `provedor/modelo`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from dark_factory.providers.base import AdapterEvent, SessaoSpec
from dark_factory.providers.isolamento import Fronteira, Nivel
from dark_factory.providers.por_turno import AdaptadorPorTurno

PASSO_COM_FERRAMENTA = "tool-calls"


def traduzir(evento: dict[str, Any], custo_do_turno: float) -> tuple[list[AdapterEvent], float]:
    """Tradução do stream JSON do OpenCode (step_start, text, tool_use, step_finish, error).
    Cada chamada ao modelo é um passo; o passo que não termina pedindo ferramentas encerra o turno. O custo vem
    por passo e é somado até o fim do turno."""
    tipo = evento.get("type")
    parte = evento.get("part") or {}
    if tipo == "step_start":
        return [AdapterEvent("sessao", {"sessao_id": evento.get("sessionID"), "modelo": None})], custo_do_turno
    if tipo == "text":
        texto = parte.get("text") or ""
        return ([AdapterEvent("texto", {"texto": texto})] if texto else []), custo_do_turno
    if tipo == "tool_use":
        estado = parte.get("state") or {}
        return [AdapterEvent("ferramenta", {"nome": parte.get("tool"), "entrada": estado.get("input")})], custo_do_turno
    if tipo == "step_finish":
        tokens = parte.get("tokens") or {}
        cache = tokens.get("cache") or {}
        entrada = int(tokens.get("input", 0) or 0)
        em_cache = int(cache.get("read", 0) or 0) + int(cache.get("write", 0) or 0)
        uso = AdapterEvent(
            "uso",
            tokens_in=entrada,
            tokens_out=int(tokens.get("output", 0) or 0) + int(tokens.get("reasoning", 0) or 0),
            tokens_cache=em_cache,
            contexto=entrada + em_cache,
        )
        custo_do_turno += float(parte.get("cost") or 0.0)
        if parte.get("reason") == PASSO_COM_FERRAMENTA:
            return [uso], custo_do_turno
        fim = AdapterEvent("fim_turno", {"erro": False, "sessao_id": evento.get("sessionID")}, custo_usd=custo_do_turno)
        return [uso, fim], 0.0
    if tipo == "error":
        erro = evento.get("error") or {}
        mensagem = (erro.get("data") or {}).get("message") or erro.get("name") or "erro do OpenCode"
        return [AdapterEvent("erro", {"mensagem": mensagem})], custo_do_turno
    return [], custo_do_turno


def raiz_do_git(pasta: Path) -> Path:
    """A raiz do projeto para o OpenCode: o git acima da pasta, ou a própria pasta fora de um git."""
    saida = subprocess.run(
        ["git", "-C", str(pasta), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    return Path(saida.stdout.strip()) if saida.returncode == 0 else pasta


class OpenCodeAdapter(AdaptadorPorTurno):
    nome = "opencode"

    def __init__(self, binario: str = "opencode") -> None:
        super().__init__(binario)
        self._custo_do_turno = 0.0

    def argumentos(self, spec: SessaoSpec, mensagem: str) -> list[str]:
        # Sem pedido de permissão (não há quem responda); o que as regras negam continua negado.
        args = [self.binario, "run", "--format", "json", "-m", spec.modelo, "--dangerously-skip-permissions"]
        if self._sessao_id:
            args += ["--session", self._sessao_id]
        return [*args, "--", mensagem]  # sem o --, uma mensagem que começa com - vira opção

    def traduzir_evento(self, bruto: dict[str, Any]) -> list[AdapterEvent]:
        eventos, self._custo_do_turno = traduzir(bruto, self._custo_do_turno)
        return eventos

    def configuracao(self, spec: SessaoSpec) -> dict[str, Any]:
        fronteira = spec.fronteira or Fronteira(Nivel.NENHUM, spec.cwd, spec.dir_runtime, ())
        mcps = {
            nome: {"type": "remote", "url": s["url"], "enabled": True}
            if "url" in s
            else {"type": "local", "command": [s["command"], *s.get("args", [])], "enabled": True}
            for nome, s in spec.mcp_servers.items()
        }
        return {
            "$schema": "https://opencode.ai/config.json",
            "instructions": [str(spec.contexto_md)],
            "mcp": mcps,
            "permission": fronteira.permissoes_opencode(spec.negar_comandos, raiz_do_git(spec.cwd)),
        }

    def preparar(self, spec: SessaoSpec) -> None:
        spec.dir_runtime.mkdir(parents=True, exist_ok=True)
        arquivo = spec.dir_runtime / "opencode.json"
        arquivo.write_text(json.dumps(self.configuracao(spec), indent=2), encoding="utf-8")
        arquivo.chmod(0o600)

    def ambiente(self, spec: SessaoSpec) -> dict[str, str]:
        return {"OPENCODE_CONFIG": str(spec.dir_runtime / "opencode.json")}
