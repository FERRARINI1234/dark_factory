"""`verificar-provedores` contra um CLI falso: o contrato passa, e um campo do stream que muda é acusado."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.domain.models import Provedor
from dark_factory.providers.contrato import gravar_validada, ler_validadas, verificar
from tests.support.sessao import cli_falso

pytestmark = pytest.mark.posix

INIT: dict[str, object] = {"type": "system", "subtype": "init", "session_id": "chat-9", "model": "composer-2.5"}
RESULT: dict[str, object] = {
    "type": "result",
    "subtype": "success",
    "result": "pronto",
    "session_id": "chat-9",
    "usage": {"inputTokens": 10, "outputTokens": 3},
}


def _texto(tipo: str) -> dict[str, object]:
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": tipo, "text": "pronto"}]}}


async def test_cli_que_cumpre_o_contrato_passa_e_a_versao_e_gravada(tmp_path: Path) -> None:
    binario = cli_falso(tmp_path, [INIT, _texto("text"), RESULT])
    v = await verificar(Provedor.CURSOR, tmp_path / "v", binario=binario)
    assert v.ok, v.problemas
    gravar_validada(v)
    assert "validado_em" in ler_validadas()["cursor"]


async def test_campo_de_texto_que_mudou_e_acusado_citando_o_campo(tmp_path: Path) -> None:
    binario = cli_falso(tmp_path, [INIT, _texto("output_text"), RESULT])
    v = await verificar(Provedor.CURSOR, tmp_path / "v", binario=binario)
    assert not v.ok
    assert any("sem texto" in p and "campo de texto" in p for p in v.problemas)


async def test_sem_session_id_nao_ha_como_retomar_e_isso_e_acusado(tmp_path: Path) -> None:
    sem_sessao = {k: v for k, v in RESULT.items() if k != "session_id"}
    init = {k: v for k, v in INIT.items() if k != "session_id"}
    binario = cli_falso(tmp_path, [init, _texto("text"), sem_sessao])
    v = await verificar(Provedor.CURSOR, tmp_path / "v", binario=binario)
    assert not v.ok
    assert any("sem sessao_id" in p and "session_id" in p for p in v.problemas)
