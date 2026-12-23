"""Conecta o Claude Code ou o Cursor do usuário à fábrica: skills, commands e o MCP de administração."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

NOME_MCP = "dark-factory-admin"


@dataclass(frozen=True, slots=True)
class Ferramenta:
    nome: str
    pasta_usuario: str  # relativa ao HOME; também é o nome da pasta no projeto (.claude / .cursor)
    pasta_commands: str  # dentro de integracoes/


FERRAMENTAS = {
    "claude": Ferramenta("Claude Code", ".claude", "claude-code"),
    "cursor": Ferramenta("Cursor", ".cursor", "cursor"),
}


def pasta_integracoes() -> Path:
    """integracoes/ empacotada no wheel ou, num clone do repositório, a da raiz."""
    empacotada = Path(str(resources.files("dark_factory"))) / "integracoes"
    if empacotada.is_dir():
        return empacotada
    return Path(__file__).resolve().parents[3] / "integracoes"


def instalar_arquivos(alvo: str, destino: Path, origem: Path | None = None) -> list[Path]:
    """Copia as skills dark-factory-* e os commands df-* para <destino>/skills e <destino>/commands."""
    origem = origem or pasta_integracoes()
    ferramenta = FERRAMENTAS[alvo]
    instalados: list[Path] = []
    for skill in sorted((origem / "skills").iterdir()):
        if (skill / "SKILL.md").is_file():
            alvo_skill = destino / "skills" / skill.name
            shutil.rmtree(alvo_skill, ignore_errors=True)
            shutil.copytree(skill, alvo_skill)
            instalados.append(alvo_skill)
    pasta_cmd = destino / "commands"
    pasta_cmd.mkdir(parents=True, exist_ok=True)
    for cmd in sorted((origem / ferramenta.pasta_commands / "commands").glob("*.md")):
        shutil.copyfile(cmd, pasta_cmd / cmd.name)
        instalados.append(pasta_cmd / cmd.name)
    return instalados


def registrar_mcp_cursor(arquivo: Path, url: str) -> None:
    """Acrescenta o MCP de administração ao mcp.json do Cursor, preservando os outros servidores."""
    config = json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else {}
    config.setdefault("mcpServers", {})[NOME_MCP] = {"url": url}
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    arquivo.chmod(0o600)  # a URL leva o token de administração


Executor = Callable[[list[str]], int]


def _executar(cmd: list[str]) -> int:
    return subprocess.run(cmd, capture_output=True, text=True, check=False).returncode


def registrar_mcp_claude(url: str, executar: Executor = _executar) -> bool:
    """Registra o MCP no escopo de usuário do Claude Code (substitui um registro anterior)."""
    executar(["claude", "mcp", "remove", "--scope", "user", NOME_MCP])
    return executar(["claude", "mcp", "add", "--transport", "http", "--scope", "user", NOME_MCP, url]) == 0
