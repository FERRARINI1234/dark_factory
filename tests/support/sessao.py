"""Builders para testar adaptadores de provedor sem o CLI real."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

from dark_factory.providers.base import SessaoSpec

PERSONA_DA_SESSAO = "u1"


def sessao_spec(pasta: Path, *, retomar_id: str | None = None, negar_comandos: tuple[str, ...] = ()) -> SessaoSpec:
    """Sessão da persona `u1` com cwd em `pasta`, runtime em `pasta/rt` e só o MCP da fábrica."""
    contexto = pasta / "ctx.md"
    contexto.write_text("contexto")
    return SessaoSpec(
        persona_uuid=PERSONA_DA_SESSAO,
        cwd=pasta,
        modelo="m",
        contexto_md=contexto,
        dir_runtime=pasta / "rt",
        mcp_servers={"dark-factory": {"type": "http", "url": "http://127.0.0.1:1/mcp/tok"}},
        retomar_id=retomar_id,
        negar_comandos=negar_comandos,
    )


def cli_falso(pasta: Path, linhas: list[dict[str, object]], antes: str = "") -> str:
    """Executável que imprime `linhas` como NDJSON e sai: um provedor que responde sempre igual.

    `antes`: código Python rodado antes de imprimir (ex.: gravar o argv, escrever no stderr).
    Devolve o caminho do script, para passar como `binario` ao adaptador.
    """
    script = pasta / "cli_falso.py"
    corpo = antes + "\n" + "\n".join(f"print({json.dumps(json.dumps(linha))}, flush=True)" for linha in linhas)
    script.write_text(f"#!{sys.executable}\n{corpo}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)
