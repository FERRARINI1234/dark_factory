"""`doctor` avisa quando a versão de um CLI de provedor está fora da faixa validada."""

from __future__ import annotations

import pytest

from dark_factory.cli import aviso_de_versao


@pytest.mark.parametrize(
    ("cli", "versao"),
    [
        ("claude", "2.1.357 (Claude Code)"),
        ("cursor (agent)", "2026.12.15-99da7c2"),
        ("gh", "gh version 2.4.0"),
    ],
)
def test_versao_validada_ou_sem_faixa_conhecida_nao_gera_aviso(cli: str, versao: str) -> None:
    assert aviso_de_versao(cli, versao) is None


def test_claude_fora_da_faixa_validada_gera_aviso() -> None:
    assert "validado com 2.1.x" in (aviso_de_versao("claude", "2.3.0 (Claude Code)") or "")


def test_versao_verificada_na_maquina_vale_mais_que_a_do_codigo() -> None:
    from dark_factory.domain.models import Provedor
    from dark_factory.providers.contrato import Verificacao, gravar_validada

    gravar_validada(Verificacao(Provedor.CLAUDE, "2.3.1"))
    assert aviso_de_versao("claude", "2.3.9 (Claude Code)") is None
    aviso = aviso_de_versao("claude", "2.1.357 (Claude Code)") or ""
    assert "validado com 2.3.x (nesta máquina)" in aviso and "verificar-provedores" in aviso
