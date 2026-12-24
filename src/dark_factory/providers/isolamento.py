"""Isolamento das personas sem container: o que cada sessão e cada gate podem ler e escrever.

A fronteira é calculada num só lugar e traduzida para cada destino: o `--settings` do Claude Code, o
`.cursor/cli.json` do Cursor e o sandbox nativo do sistema para o gate (bubblewrap no Linux, Seatbelt no
macOS). Ver docs/ISOLATION.md.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

SEGREDOS_HOME = (".ssh", ".aws", ".azure", ".config/gh", ".gnupg", ".netrc", ".dark_factory")
"""Caminhos do home que nenhuma persona lê, em nenhum nível acima de `nenhum`."""
PADRAO_ENV = "**/.env*"
CACHES_HOME = (".cache", "Library/Caches")
"""O gate em sandbox pode escrever nos caches de ferramentas (uv, pip, npm), além do worktree."""
INSTALAR_LINUX = "sudo apt-get install bubblewrap socat"


class Nivel(StrEnum):
    NENHUM = "nenhum"
    REGRAS = "regras"
    SANDBOX = "sandbox"


PROVEDORES_SO_REGRAS = ("cursor", "opencode")
"""CLIs sem sandbox próprio que restrinja a leitura (spikes em docs/ISOLATION.md): no nível `sandbox`, ficam em
`regras`."""


def nivel_efetivo(nivel: Nivel, provedor: str) -> Nivel:
    if nivel is Nivel.SANDBOX and provedor in PROVEDORES_SO_REGRAS:
        return Nivel.REGRAS
    return nivel


class IsolamentoIndisponivel(RuntimeError):
    """O nível pedido precisa de algo que não está instalado: a fábrica não sobe com menos isolamento."""


@dataclass(frozen=True, slots=True)
class Fronteira:
    """O que uma sessão pode tocar: escreve em `trabalho` e `temporario`; não lê nem escreve em `negados`."""

    nivel: Nivel
    trabalho: Path
    temporario: Path
    negados: tuple[Path, ...]

    @property
    def ativa(self) -> bool:
        return self.nivel is not Nivel.NENHUM

    def settings_claude(self, negar_comandos: tuple[str, ...]) -> dict[str, Any]:
        """`--settings` do Claude Code: as regras valem em `bypassPermissions` e o sandbox cobre o Bash."""
        deny = [regra for c in negar_comandos for regra in (f"Bash({c})", f"Bash({c}:*)")]
        permissoes: dict[str, Any] = {"deny": deny}
        settings: dict[str, Any] = {"permissions": permissoes}
        if not self.ativa:
            return settings
        for p in self.negados:
            deny += [f"Read(/{p}/**)", f"Edit(/{p}/**)", f"Read(/{p})", f"Edit(/{p})"]
        deny += [f"Read({PADRAO_ENV})", f"Edit({PADRAO_ENV})"]
        permissoes["blockReadsOutsideWorkingDirectories"] = True
        if self.nivel is Nivel.SANDBOX:
            settings["sandbox"] = {
                "enabled": True,
                "allowUnsandboxedCommands": False,
                "filesystem": {
                    "allowWrite": [str(self.trabalho), str(self.temporario)],
                    "denyRead": [str(p) for p in self.negados],
                },
            }
        return settings

    def permissoes_opencode(self, negar_comandos: tuple[str, ...], raiz_projeto: Path) -> dict[str, Any]:
        """`permission` do OpenCode (spike 1.17.7, docs/ISOLATION.md). Os padrões de leitura e edição são relativos
        à raiz do projeto, que para o OpenCode é a raiz do git acima da pasta da sessão (a fábrica); o que fica
        fora dela é negado por `external_directory`. `*` cobre subpastas."""
        bash: dict[str, str] = {"*": "allow"}
        for c in negar_comandos:
            bash[c] = bash[f"{c} *"] = "deny"
        permissoes: dict[str, Any] = {"bash": bash}
        if not self.ativa:
            return permissoes
        caminhos: dict[str, str] = {"*": "allow", ".env*": "deny", "*/.env*": "deny"}
        for p in self.negados:
            if p.is_relative_to(raiz_projeto):
                relativo = p.relative_to(raiz_projeto).as_posix()
                caminhos[relativo] = caminhos[f"{relativo}/*"] = "deny"
        permissoes.update(read=caminhos, edit=dict(caminhos), external_directory="deny")
        return permissoes

    def regras_cursor(self, negar_comandos: tuple[str, ...]) -> dict[str, Any]:
        """`.cursor/cli.json`, lido da pasta onde o processo do Cursor roda (a pasta da sessão)."""
        deny = [f"Shell({c})" for c in negar_comandos]
        if self.ativa:
            for p in self.negados:
                deny += [f"Read({p}/**)", f"Write({p}/**)"]
            deny += [f"Read({PADRAO_ENV})", f"Write({PADRAO_ENV})"]
        return {"permissions": {"allow": [], "deny": deny}}


def fronteira(
    nivel: Nivel,
    raiz_fabrica: Path,
    trabalho: Path,
    temporario: Path,
    extras: tuple[str, ...] = (),
    home: Path | None = None,
) -> Fronteira:
    """Nega a fábrica inteira (git, runtime, specs, personas, clone bare) menos a pasta de trabalho da persona,
    os worktrees das outras personas, os segredos do home e a lista extra da fábrica."""
    home = home or Path.home()
    negados: list[Path] = []
    if nivel is not Nivel.NENHUM:
        negados += [p for p in sorted(raiz_fabrica.iterdir()) if p.name != "worktrees"] if raiz_fabrica.exists() else []
        worktrees = raiz_fabrica / "worktrees"
        if worktrees.exists():
            minha = trabalho.resolve()
            negados += [p for p in sorted(worktrees.iterdir()) if not minha.is_relative_to(p.resolve())]
        negados += [home / s for s in SEGREDOS_HOME]
        negados += [Path(e).expanduser() for e in extras]
    return Fronteira(nivel, trabalho, temporario, tuple(negados))


def temporario_de(chave: str) -> Path:
    """Temporário próprio de uma sessão ou gate, fora da fábrica (cuja raiz é negada)."""
    pasta = Path(tempfile.gettempdir()) / "dark-factory" / chave
    pasta.mkdir(parents=True, exist_ok=True)
    return pasta


def comando_do_gate(f: Fronteira, comando: str) -> list[str]:
    """O comando do gate, embrulhado no sandbox do sistema quando o nível é `sandbox`."""
    if f.nivel is not Nivel.SANDBOX:
        return ["sh", "-c", comando]
    if sys.platform == "darwin":
        return ["sandbox-exec", "-p", perfil_seatbelt(f), "sh", "-c", comando]
    return [*argumentos_bwrap(f), "sh", "-c", comando]


def argumentos_bwrap(f: Fronteira, home: Path | None = None) -> list[str]:
    """Sistema todo só leitura; escrita no worktree, no temporário e nos caches; negados escondidos."""
    home = home or Path.home()
    args = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--die-with-parent", "--unshare-pid"]
    gravaveis = [f.trabalho, f.temporario, *(home / c for c in CACHES_HOME)]
    for p in gravaveis:
        if p.exists():
            args += ["--bind", str(p), str(p)]
    for p in f.negados:
        if p.is_dir():
            args += ["--tmpfs", str(p)]
        elif p.exists():
            args += ["--ro-bind", "/dev/null", str(p)]
    return [*args, "--chdir", str(f.trabalho), "--"]


def perfil_seatbelt(f: Fronteira, home: Path | None = None) -> str:
    """Perfil do `sandbox-exec` no macOS, com a mesma fronteira do bubblewrap."""
    home = home or Path.home()
    gravaveis = [f.trabalho, f.temporario, *(home / c for c in CACHES_HOME), Path("/private/tmp"), Path("/dev")]
    linhas = ["(version 1)", "(allow default)", '(deny file-write* (subpath "/"))']
    linhas += [f'(allow file-write* (subpath "{p.resolve() if p.exists() else p}"))' for p in gravaveis]
    linhas += [f'(deny file-read* file-write* (subpath "{p}"))' for p in f.negados]
    return "\n".join(linhas)


def verificar_sandbox_disponivel() -> str | None:
    """None se o sandbox do sistema funciona aqui; senão, o motivo com o que fazer."""
    if sys.platform == "darwin":
        return None if shutil.which("sandbox-exec") else "o sandbox-exec do macOS não foi encontrado"
    if not shutil.which("bwrap"):
        return f"o bubblewrap não está instalado: {INSTALAR_LINUX}"
    teste = subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "true"], capture_output=True, text=True, timeout=10
    )
    if teste.returncode != 0:
        return (
            f"o bubblewrap não consegue criar o sandbox ({teste.stderr.strip() or teste.returncode}); no Ubuntu, "
            "o AppArmor pode bloquear namespaces sem privilégio: veja docs/ISOLATION.md"
        )
    if not shutil.which("socat"):
        return f"o socat não está instalado (o sandbox do Claude Code usa): {INSTALAR_LINUX}"
    return None


def exigir(nivel: Nivel) -> None:
    """A fábrica nunca cai em silêncio para menos isolamento: sem o sandbox, recusa subir no nível `sandbox`."""
    if nivel is Nivel.SANDBOX and (motivo := verificar_sandbox_disponivel()):
        raise IsolamentoIndisponivel(f"isolamento 'sandbox' indisponível: {motivo}")
