from __future__ import annotations

import time
from pathlib import Path

from dark_factory.domain.models import Gate
from dark_factory.quality.gates import LIMITE_FINAL, Gates


async def test_gate_que_passa_grava_log(tmp_path: Path) -> None:
    r = await Gates(tmp_path / ".runtime").rodar(Gate("echo tudo verde"), tmp_path, "SPEC-001", "merge")
    assert r.ok and r.codigo == 0 and "tudo verde" in r.final
    assert r.log.parent == tmp_path / ".runtime" / "gates" / "spec-001"


async def test_gate_que_falha_traz_o_final_da_saida(tmp_path: Path) -> None:
    comando = "for i in $(seq 1 500); do echo linha-$i; done; echo erro-final >&2; exit 3"
    r = await Gates(tmp_path).rodar(Gate(comando), tmp_path, "SPEC-001", "integracao-T-01")
    assert not r.ok and r.codigo == 3
    assert "erro-final" in r.final and "linha-1\n" not in r.final and len(r.final) <= LIMITE_FINAL
    assert "código 3" in r.resumo() and str(r.log) in r.resumo()


async def test_gate_que_estoura_o_tempo_mata_o_grupo(tmp_path: Path) -> None:
    inicio = time.monotonic()
    r = await Gates(tmp_path).rodar(Gate("sleep 30 & sleep 30", timeout_s=1), tmp_path, "SPEC-001", "merge")
    assert not r.ok and r.codigo is None and time.monotonic() - inicio < 10
    assert "estourou 1 s" in r.resumo()


def test_aviso_de_versao_dos_clis() -> None:
    from dark_factory.cli import aviso_de_versao

    assert aviso_de_versao("claude", "2.1.357 (Claude Code)") is None
    assert "validado com 2.1.x" in (aviso_de_versao("claude", "2.3.0 (Claude Code)") or "")
    assert aviso_de_versao("cursor (agent)", "2026.12.15-99da7c2") is None
    assert aviso_de_versao("gh", "gh version 2.4.0") is None
