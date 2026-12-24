"""Skills e commands de integracoes/: formato válido nos dois clientes, ferramentas que existem e instalação."""

from __future__ import annotations

import json
import re
from pathlib import Path

import frontmatter
import pytest
from typer.testing import CliRunner

from dark_factory.admin.conectar import (
    FERRAMENTAS,
    NOME_MCP,
    instalar_arquivos,
    pasta_integracoes,
    registrar_mcp_claude,
    registrar_mcp_cursor,
)
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.cli import app
from dark_factory.store.factory_store import FactoryStore
from tests.support.orquestracao import MontarCena, eco

INTEGRACOES = pasta_integracoes()
SKILLS = sorted(p for p in (INTEGRACOES / "skills").iterdir() if p.is_dir())
FERRAMENTA_CITADA = re.compile(r"`((?:admin_|registrar_demanda)\w*)")
COMANDO_CITADO = re.compile(r"`dark-factory ([a-z-]+)")


def _textos() -> list[Path]:
    return sorted(INTEGRACOES.rglob("*.md"))


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.name)
def test_skill_tem_frontmatter_que_claude_e_cursor_aceitam(skill: Path) -> None:
    meta = frontmatter.load(skill / "SKILL.md").metadata
    assert meta["name"] == skill.name
    assert "Use quando" in str(meta["description"]) and len(str(meta["description"])) <= 1024


@pytest.mark.parametrize("alvo", sorted(FERRAMENTAS))
def test_os_dois_clientes_tem_os_mesmos_commands(alvo: str) -> None:
    pasta = INTEGRACOES / FERRAMENTAS[alvo].pasta_commands / "commands"
    nomes = {p.name for p in pasta.glob("*.md")}
    assert nomes == {p.name for p in (INTEGRACOES / "claude-code" / "commands").glob("*.md")}
    for cmd in pasta.glob("*.md"):
        texto = cmd.read_text(encoding="utf-8")
        if alvo == "claude":
            assert frontmatter.loads(texto).metadata["description"]
        else:
            assert not texto.startswith("---") and "$ARGUMENTS" not in texto


async def test_ferramentas_citadas_existem_no_mcp_de_administracao(
    fabrica_clonada: FactoryStore, montar_cena: MontarCena
) -> None:
    mcp = criar_mcp_admin(montar_cena(fabrica_clonada, padrao=eco).orq, "t")
    existentes = {t.name for t in await mcp.list_tools()}
    citadas = {nome for arq in _textos() for nome in FERRAMENTA_CITADA.findall(arq.read_text(encoding="utf-8"))}
    assert citadas and citadas <= existentes, citadas - existentes


def test_comandos_da_cli_citados_existem() -> None:
    citados = {c for arq in _textos() for c in COMANDO_CITADO.findall(arq.read_text(encoding="utf-8"))}
    for comando in citados:
        assert CliRunner().invoke(app, [comando, "--help"]).exit_code == 0, comando


@pytest.mark.parametrize("alvo", sorted(FERRAMENTAS))
def test_instalar_copia_skills_e_commands_e_e_idempotente(alvo: str, tmp_path: Path) -> None:
    destino = tmp_path / FERRAMENTAS[alvo].pasta_usuario
    (destino / "commands").mkdir(parents=True)
    (destino / "commands" / "meu.md").write_text("do usuário")
    instalar_arquivos(alvo, destino)
    instalados = instalar_arquivos(alvo, destino)
    assert (destino / "skills" / "dark-factory-operar" / "SKILL.md").is_file()
    assert (destino / "commands" / "df-status.md").is_file()
    assert (destino / "commands" / "meu.md").read_text() == "do usuário"
    assert (destino / "commands" / "df-iniciar.md").is_file()
    assert len(instalados) == len(SKILLS) + 8


def test_mcp_do_cursor_preserva_outros_servidores(tmp_path: Path) -> None:
    arquivo = tmp_path / "mcp.json"
    arquivo.write_text(json.dumps({"mcpServers": {"context7": {"url": "https://x"}}}))
    registrar_mcp_cursor(arquivo, "http://127.0.0.1:7800/admin/abc")
    registrar_mcp_cursor(arquivo, "http://127.0.0.1:7801/admin/abc")
    servidores = json.loads(arquivo.read_text())["mcpServers"]
    assert servidores == {"context7": {"url": "https://x"}, NOME_MCP: {"url": "http://127.0.0.1:7801/admin/abc"}}
    assert arquivo.stat().st_mode & 0o777 == 0o600


def test_mcp_do_claude_substitui_registro_anterior() -> None:
    chamadas: list[list[str]] = []

    def executar(cmd: list[str]) -> int:
        chamadas.append(cmd)
        return 0

    assert registrar_mcp_claude("http://u", executar)
    assert chamadas[0][:3] == ["claude", "mcp", "remove"]
    assert chamadas[1][-2:] == [NOME_MCP, "http://u"] and "--scope" in chamadas[1]


def test_cli_conectar_cursor_num_projeto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "eu"))
    r = CliRunner().invoke(app, ["conectar", "cursor", "--projeto", str(tmp_path / "proj"), "--porta", "7811"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "proj" / ".cursor" / "commands" / "df-demanda.md").is_file()
    url = json.loads((tmp_path / "eu" / ".cursor" / "mcp.json").read_text())["mcpServers"][NOME_MCP]["url"]
    assert url.startswith("http://127.0.0.1:7811/admin/")
    assert CliRunner().invoke(app, ["conectar", "vim"]).exit_code == 1
