"""Caixa de mensagens por persona."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dark_factory.domain.models import Mensagem, TipoMensagem
from dark_factory.orchestrator.mailbox import DestinatarioDesconhecido, Mailbox


def _msg(para: str) -> Mensagem:
    return Mensagem("m1", "usuario", para, TipoMensagem.MENSAGEM, "oi", datetime.now(UTC))


def test_mensagem_para_uuid_desconhecido_e_recusada_com_erro_claro(tmp_path: Path) -> None:
    entregues: list[Mensagem] = []
    caixa = Mailbox(tmp_path, entregues.append, existe=lambda uuid: uuid == "u1")
    caixa.entregar(_msg("u1"))
    with pytest.raises(DestinatarioDesconhecido, match="'u9'"):
        caixa.entregar(_msg("u9"))
    assert [m.para for m in entregues] == ["u1"] and caixa.pendentes("u9") == []
