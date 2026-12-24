"""Isolamento de verdade: o gate no sandbox do sistema, o layout de worktrees por persona e o serve que recusa
subir sem sandbox."""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dark_factory import cli
from dark_factory.domain.models import Gate
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.isolamento import Nivel, verificar_sandbox_disponivel
from dark_factory.quality.gates import Gates
from dark_factory.store.factory_store import FactoryStore

sem_sandbox = verificar_sandbox_disponivel()


@pytest.mark.skipif(not os.environ.get("CI"), reason="só no CI, que instala o sandbox")
def test_no_ci_o_sandbox_esta_disponivel() -> None:
    """Sem isto, o teste do sandbox de verdade seria pulado em silêncio e um sandbox quebrado passaria."""
    assert sem_sandbox is None


@pytest.mark.skipif(sem_sandbox is not None, reason=f"sandbox do sistema indisponível: {sem_sandbox}")
async def test_gate_em_sandbox_nao_le_segredo_nem_escreve_fora_do_worktree(tmp_path: Path) -> None:
    raiz = tmp_path / "fab"
    worktree = raiz / "worktrees" / "diego-1" / "spec-001"
    worktree.mkdir(parents=True)
    (raiz / ".runtime").mkdir()
    segredo = tmp_path / "segredo"
    segredo.mkdir()
    (segredo / "chave").write_text("SEGREDO")
    fora = tmp_path / "fora.txt"
    gates = Gates(raiz / ".runtime", isolamento=lambda: (Nivel.SANDBOX, (str(segredo),)))

    async def rodar(comando: str) -> bool:
        return (await gates.rodar(Gate(comando=comando, timeout_s=30), worktree, "SPEC-001", "teste")).ok

    assert await rodar("echo ok > dentro.txt") and (worktree / "dentro.txt").exists()
    assert not await rodar(f"cat {segredo / 'chave'}")
    assert not await rodar(f"echo x > {fora}") and not fora.exists()
    assert not await rodar(f"ls {raiz / '.runtime'}/gates")


async def test_gate_no_nivel_regras_roda_sem_sandbox(tmp_path: Path) -> None:
    gates = Gates(tmp_path / ".runtime", isolamento=lambda: (Nivel.REGRAS, ()))
    r = await gates.rodar(Gate(comando="echo ok > f.txt", timeout_s=30), tmp_path, "SPEC-001", "teste")
    assert r.ok and (tmp_path / "f.txt").exists()


async def test_worktrees_ficam_na_pasta_da_persona_e_o_layout_antigo_migra(fabrica_clonada: FactoryStore) -> None:
    wt = Worktrees(fabrica_clonada.raiz)
    await wt.preparar_integracao("SPEC-001", "main")
    executor = await wt.preparar_executor("SPEC-001", "diego-bbbbbbbb")
    assert executor == fabrica_clonada.raiz / "worktrees" / "diego-bbbbbbbb" / "spec-001"
    antiga = fabrica_clonada.raiz / "worktrees" / "spec-001" / "otto-cccccccc"
    antiga.parent.mkdir(parents=True)
    subprocess.run(["git", "-C", str(wt.repo), "worktree", "add", "-q", "-b", "x", str(antiga), "main"], check=True)
    assert await wt.migrar_layout() == 1
    assert (fabrica_clonada.raiz / "worktrees" / "otto-cccccccc" / "spec-001" / "app.py").exists()
    assert not (fabrica_clonada.raiz / "worktrees" / "spec-001").exists()
    await wt.remover_spec("SPEC-001")
    assert not list((fabrica_clonada.raiz / "worktrees").glob("*/spec-001"))


def test_serve_recusa_subir_em_sandbox_sem_sandbox_do_sistema(
    fabrica: FactoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fabrica.salvar_fabrica(replace(fabrica.carregar_fabrica(), isolamento="sandbox"))
    fabrica.commit("sandbox")
    monkeypatch.setattr(
        "dark_factory.providers.isolamento.verificar_sandbox_disponivel", lambda: "o bubblewrap não está instalado"
    )
    r = CliRunner().invoke(cli.app, ["serve", "-f", str(fabrica.raiz)])
    assert r.exit_code == 1 and "isolamento 'sandbox' indisponível" in r.output and "bubblewrap" in r.output
