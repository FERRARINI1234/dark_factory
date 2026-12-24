"""Verificação de contrato de um provedor: um turno real mínimo, a retomada da sessão e o custo.

O formato do stream dos CLIs muda entre versões. `dark-factory verificar-provedores` roda isto contra o CLI
instalado, e a versão que passa fica gravada em `~/.dark_factory/provedores.json`, onde o `doctor` a compara.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dark_factory.domain.models import Provedor
from dark_factory.providers.base import AdapterEvent, ProviderAdapter, SessaoSpec
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.opencode import OpenCodeAdapter
from dark_factory.store import registry
from dark_factory.telemetry import pricing

PROMPT = "Responda só com a palavra: pronto"
CUSTO_MAXIMO_USD = 0.05
PRAZO_TURNO_S = 180.0
MODELO_PADRAO = {
    Provedor.CLAUDE: "claude-haiku-5-5",
    Provedor.CURSOR: "composer-2.5",
    Provedor.OPENCODE: "anthropic/claude-haiku-5-5",
}
BINARIO_PADRAO = {Provedor.CLAUDE: "claude", Provedor.CURSOR: "agent", Provedor.OPENCODE: "opencode"}
ARQUIVO = "provedores.json"


@dataclass
class Turno:
    texto: str = ""
    tokens: int = 0
    custo_usd: float = 0.0
    sessao_id: str | None = None
    terminou: bool = False


@dataclass
class Verificacao:
    provedor: Provedor
    versao: str
    problemas: list[str] = field(default_factory=list)
    custo_usd: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.problemas


ADAPTADORES: dict[Provedor, type[ClaudeAdapter] | type[CursorAdapter] | type[OpenCodeAdapter]] = {
    Provedor.CLAUDE: ClaudeAdapter,
    Provedor.CURSOR: CursorAdapter,
    Provedor.OPENCODE: OpenCodeAdapter,
}


def _adaptador(provedor: Provedor, binario: str) -> ProviderAdapter:
    return ADAPTADORES[provedor](binario)


def versao_instalada(binario: str) -> str:
    try:
        saida = subprocess.run([binario, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    achada = re.search(r"\d+(?:\.\d+)+(?:-\w+)?", saida)
    return achada.group(0) if achada else saida.strip()


async def _turno(adaptador: ProviderAdapter, spec: SessaoSpec, modelo: str) -> Turno:
    t = Turno()
    tokens_in = tokens_out = 0
    await adaptador.start(spec, PROMPT)

    async def consumir() -> None:
        nonlocal tokens_in, tokens_out
        ev: AdapterEvent
        async for ev in adaptador.eventos():
            if ev.tipo == "texto":
                t.texto += str(ev.dados.get("texto", ""))
            elif ev.tipo == "uso":
                tokens_in += ev.tokens_in
                tokens_out += ev.tokens_out
            elif ev.tipo == "fim_turno":
                t.custo_usd = (
                    ev.custo_usd if ev.custo_usd is not None else pricing.estimar(modelo, tokens_in, tokens_out, 0, {})
                )
                t.terminou = True
                return
            elif ev.tipo == "encerrada":
                return

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(consumir(), PRAZO_TURNO_S)
    t.tokens = tokens_in + tokens_out
    t.sessao_id = adaptador.sessao_id
    await adaptador.stop()
    return t


async def verificar(
    provedor: Provedor, pasta: Path, binario: str | None = None, modelo: str | None = None
) -> Verificacao:
    """Dois turnos: um novo e outro retomando a mesma sessão. Cada problema cita o campo que faltou."""
    binario = binario or BINARIO_PADRAO[provedor]
    modelo = modelo or MODELO_PADRAO[provedor]
    v = Verificacao(provedor, versao_instalada(binario))
    pasta.mkdir(parents=True, exist_ok=True)
    contexto = pasta / "contexto.md"
    contexto.write_text("Verificação de contrato do dark_factory. Responda curto.\n", encoding="utf-8")
    spec = SessaoSpec("verificacao", pasta, modelo, contexto, pasta / "rt", {})
    primeiro = await _turno(_adaptador(provedor, binario), spec, modelo)
    v.problemas += _conferir(primeiro, "1º turno")
    if primeiro.sessao_id:
        retomada = await _turno(_adaptador(provedor, binario), _retomar(spec, primeiro.sessao_id), modelo)
        v.problemas += _conferir(retomada, "retomada")
        if retomada.sessao_id != primeiro.sessao_id:
            v.problemas.append(
                f"retomada: sessao_id mudou ({primeiro.sessao_id} → {retomada.sessao_id}); o --resume não pegou"
            )
        v.custo_usd = primeiro.custo_usd + retomada.custo_usd
    else:
        v.custo_usd = primeiro.custo_usd
    if v.custo_usd > CUSTO_MAXIMO_USD:
        v.problemas.append(f"custo US$ {v.custo_usd:.4f} acima do limite de US$ {CUSTO_MAXIMO_USD}")
    return v


def _retomar(spec: SessaoSpec, sessao_id: str) -> SessaoSpec:
    return SessaoSpec(spec.persona_uuid, spec.cwd, spec.modelo, spec.contexto_md, spec.dir_runtime, {}, sessao_id)


def _conferir(t: Turno, rotulo: str) -> list[str]:
    problemas = []
    if not t.terminou:
        problemas.append(f"{rotulo}: o turno não terminou (sem evento fim_turno: o 'result' do stream mudou?)")
    if not t.texto.strip():
        problemas.append(f"{rotulo}: sem texto da resposta (o campo de texto do stream mudou?)")
    if t.tokens <= 0:
        problemas.append(f"{rotulo}: sem uso de tokens (o campo 'usage' do stream mudou?)")
    if not t.sessao_id:
        problemas.append(f"{rotulo}: sem sessao_id (o campo 'session_id' do stream mudou?)")
    return problemas


def gravar_validada(v: Verificacao) -> None:
    arquivo = registry.home() / ARQUIVO
    dados = ler_validadas()
    dados[v.provedor.value] = {"versao": v.versao, "validado_em": datetime.now().astimezone().isoformat()}
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(json.dumps(dados, indent=2), encoding="utf-8")


def ler_validadas() -> dict[str, dict[str, str]]:
    try:
        dados = json.loads((registry.home() / ARQUIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}
