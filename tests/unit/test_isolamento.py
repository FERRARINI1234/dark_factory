"""Fronteira de isolamento e a tradução para o Claude Code, o Cursor, o bubblewrap e o Seatbelt."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.domain.models import Fabrica, Gate
from dark_factory.providers.isolamento import (
    Fronteira,
    Nivel,
    argumentos_bwrap,
    comando_do_gate,
    fronteira,
    nivel_efetivo,
    perfil_seatbelt,
)
from dark_factory.quality.gates import ambiente_do_gate
from dark_factory.store.codec import fabrica_de_meta, fabrica_para_meta


@pytest.fixture
def fab(tmp_path: Path) -> Path:
    raiz = tmp_path / "fab"
    for p in (
        ".git",
        ".runtime",
        "specs",
        "personas",
        "cerebro",
        "repo",
        "worktrees/diego-1/spec-001",
        "worktrees/otto-2",
    ):
        (raiz / p).mkdir(parents=True)
    (raiz / "FACTORY.md").write_text("x")
    return raiz


def _limites(fab: Path, nivel: Nivel = Nivel.REGRAS) -> Fronteira:
    return fronteira(
        nivel, fab, fab / "worktrees" / "diego-1", fab.parent / "tmp", ("~/segredos",), home=fab.parent / "home"
    )


def test_nega_a_fabrica_menos_a_pasta_da_persona_e_os_segredos_do_home(fab: Path) -> None:
    negados = set(_limites(fab).negados)
    home = fab.parent / "home"
    assert {fab / ".git", fab / ".runtime", fab / "specs", fab / "repo", fab / "FACTORY.md"} <= negados
    assert fab / "worktrees" / "otto-2" in negados
    assert fab / "worktrees" / "diego-1" not in negados and fab / "worktrees" not in negados
    assert {home / ".ssh", home / ".aws", home / ".config/gh", home / ".dark_factory"} <= negados
    assert Path("~/segredos").expanduser() in negados


def test_gate_no_worktree_de_uma_spec_nao_esconde_a_propria_pasta(fab: Path) -> None:
    limites = fronteira(Nivel.SANDBOX, fab, fab / "worktrees" / "diego-1" / "spec-001", fab.parent / "tmp")
    assert fab / "worktrees" / "diego-1" not in limites.negados


def test_nivel_nenhum_nao_nega_nada(fab: Path) -> None:
    assert _limites(fab, Nivel.NENHUM).negados == ()


def test_settings_do_claude_no_nivel_regras(fab: Path) -> None:
    s = _limites(fab).settings_claude(("sudo",))
    deny = s["permissions"]["deny"]
    assert "Bash(sudo)" in deny and "Bash(sudo:*)" in deny
    assert f"Read(/{fab}/.runtime/**)" in deny and f"Edit(/{fab}/.runtime/**)" in deny
    assert f"Read(/{fab}/.runtime/**)".startswith("Read(//")
    assert "Read(**/.env*)" in deny
    assert s["permissions"]["blockReadsOutsideWorkingDirectories"] is True and "sandbox" not in s


def test_settings_do_claude_no_nivel_sandbox_ligam_o_sandbox_estrito(fab: Path) -> None:
    s = _limites(fab, Nivel.SANDBOX).settings_claude(())
    sb = s["sandbox"]
    assert sb["enabled"] is True and sb["allowUnsandboxedCommands"] is False
    assert sb["filesystem"]["allowWrite"] == [str(fab / "worktrees" / "diego-1"), str(fab.parent / "tmp")]
    assert str(fab / ".git") in sb["filesystem"]["denyRead"]


def test_settings_do_claude_sem_isolamento_so_tem_os_comandos(fab: Path) -> None:
    assert _limites(fab, Nivel.NENHUM).settings_claude(("sudo",)) == {
        "permissions": {"deny": ["Bash(sudo)", "Bash(sudo:*)"]}
    }


def test_regras_do_cursor(fab: Path) -> None:
    deny = _limites(fab).regras_cursor(("git push",))["permissions"]["deny"]
    assert "Shell(git push)" in deny
    assert f"Read({fab}/specs/**)" in deny and f"Write({fab}/specs/**)" in deny and "Read(**/.env*)" in deny


def test_cursor_fica_em_regras_no_nivel_sandbox() -> None:
    assert nivel_efetivo(Nivel.SANDBOX, "cursor") is Nivel.REGRAS
    assert nivel_efetivo(Nivel.SANDBOX, "claude") is Nivel.SANDBOX
    assert nivel_efetivo(Nivel.REGRAS, "cursor") is Nivel.REGRAS


def test_argumentos_do_bwrap_escondem_os_negados_e_liberam_o_worktree(fab: Path) -> None:
    home = fab.parent / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".netrc").write_text("x")
    (fab.parent / "tmp").mkdir()
    limites = fronteira(Nivel.SANDBOX, fab, fab / "worktrees" / "diego-1", fab.parent / "tmp", home=home)
    args = argumentos_bwrap(limites, home=home)
    texto = " ".join(args)
    assert args[:5] == ["bwrap", "--ro-bind", "/", "/", "--dev"]
    assert f"--bind {fab / 'worktrees' / 'diego-1'} {fab / 'worktrees' / 'diego-1'}" in texto
    assert f"--tmpfs {fab / '.runtime'}" in texto and f"--tmpfs {home / '.ssh'}" in texto
    assert f"--ro-bind /dev/null {home / '.netrc'}" in texto
    assert args[-1] == "--" and args[-3:-1] == ["--chdir", str(fab / "worktrees" / "diego-1")]


def test_perfil_do_seatbelt_nega_escrita_fora_e_leitura_dos_negados(fab: Path) -> None:
    perfil = perfil_seatbelt(_limites(fab, Nivel.SANDBOX), home=fab.parent / "home")
    assert '(deny file-write* (subpath "/"))' in perfil
    assert f'(deny file-read* file-write* (subpath "{fab / ".git"}"))' in perfil
    assert "allow file-write*" in perfil and str((fab / "worktrees" / "diego-1").resolve()) in perfil


def test_comando_do_gate_so_usa_sandbox_no_nivel_sandbox(fab: Path) -> None:
    assert comando_do_gate(_limites(fab), "pytest") == ["sh", "-c", "pytest"]
    embrulhado = comando_do_gate(_limites(fab, Nivel.SANDBOX), "pytest")
    assert embrulhado[-3:] == ["sh", "-c", "pytest"] and embrulhado[0] in ("bwrap", "sandbox-exec")


def test_gate_recebe_so_o_ambiente_permitido_mais_o_que_a_fabrica_liberou() -> None:
    origem = {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "GH_TOKEN": "t",
        "AZURE_DEVOPS_EXT_PAT": "p",
        "DF_SLACK_URL": "u",
        "VIRTUAL_ENV": "/fabrica/.venv",
        "DATABASE_URL": "pg://teste",
    }
    assert ambiente_do_gate(origem, ("DATABASE_URL",)) == {
        "PATH": "/bin",
        "HOME": "/h",
        "LC_ALL": "C",
        "DATABASE_URL": "pg://teste",
    }


def test_ambiente_do_gate_vai_e_volta_pelo_factory_md() -> None:
    gate = Gate(comando="pytest", ambiente=("DATABASE_URL",))
    f = Fabrica(raiz=Path("/tmp/df"), nome="t", repo_alvo="/tmp/df/alvo", gates=gate)
    assert fabrica_de_meta(f.raiz, fabrica_para_meta(f)).gates == gate
