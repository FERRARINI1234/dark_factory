from __future__ import annotations

from pathlib import Path

from dark_factory.providers.base import VARIAVEL_PERSONA, ambiente_da_sessao
from tests.support.sessao import sessao_spec


def test_ambiente_marca_a_persona(tmp_path: Path) -> None:
    assert ambiente_da_sessao(sessao_spec(tmp_path))[VARIAVEL_PERSONA] == "u1"
