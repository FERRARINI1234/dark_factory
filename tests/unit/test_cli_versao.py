from __future__ import annotations


def test_aviso_de_versao_dos_clis() -> None:
    from dark_factory.cli import aviso_de_versao

    assert aviso_de_versao("claude", "2.1.357 (Claude Code)") is None
    assert "validado com 2.1.x" in (aviso_de_versao("claude", "2.3.0 (Claude Code)") or "")
    assert aviso_de_versao("cursor (agent)", "2026.12.15-99da7c2") is None
    assert aviso_de_versao("gh", "gh version 2.4.0") is None
