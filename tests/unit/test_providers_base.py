"""O que vale para qualquer provedor: o ambiente do processo da sessão."""

from __future__ import annotations

from pathlib import Path

from dark_factory.providers.base import VARIAVEL_PERSONA, ambiente_da_sessao
from tests.support.sessao import PERSONA_DA_SESSAO, sessao_spec


def test_ambiente_da_sessao_marca_o_processo_com_o_uuid_da_persona(tmp_path: Path) -> None:
    """A marca permite achar sessões órfãs e faz a CLI recusar comandos perigosos dentro de uma persona."""
    assert ambiente_da_sessao(sessao_spec(tmp_path))[VARIAVEL_PERSONA] == PERSONA_DA_SESSAO
