"""iniciar_tarefa não descarta trabalho que o executor deixou no worktree e ainda não foi integrado."""

from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.mcp_server.tools import Recusa
from tests.support.bancada import Bancada
from tests.support.git import commitar


async def _segunda_tarefa_com_sobra(b: Bancada) -> tuple[str, str, Path]:
    """Diego entrega a T-01; depois commita no worktree antes de iniciar a T-02 (o erro visto com o Cursor)."""
    s = b.spec("Pendente")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    t2 = b.tarefa(s, "Dois")
    pasta = b.worktree_do_diego(s)
    commitar(pasta, "dois.py", "dois = 2\n")
    return s, t2, pasta


async def test_trabalho_ja_integrado_nao_conta_como_pendente(bancada: Bancada) -> None:
    b = bancada
    s = b.spec("Limpo")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    t2 = b.tarefa(s, "Dois")
    assert await b.integracao.trabalho_pendente(s, b.worktree_do_diego(s).name) == []
    assert "em andamento" in await b.f.iniciar_tarefa(b.diego, s, t2)


async def test_iniciar_recusa_e_preserva_commits_e_arquivos_nao_integrados(bancada: Bancada) -> None:
    b = bancada
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    with pytest.raises(Recusa, match=r"dois\.py") as exc:
        await b.f.iniciar_tarefa(b.diego, s, t2)
    assert "trabalho_existente='manter'" in str(exc.value)
    assert (pasta / "dois.py").exists()
    assert b.store.obter_tarefa(s, t2).status.value == "todo"

    (pasta / "rascunho.txt").write_text("x\n")
    with pytest.raises(Recusa, match=r"não commitado: rascunho\.txt"):
        await b.f.iniciar_tarefa(b.diego, s, t2)


async def test_manter_aproveita_o_trabalho_pendente_na_nova_tarefa(bancada: Bancada) -> None:
    b = bancada
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="manter")
    assert (pasta / "dois.py").exists()
    await b.f.reportar_conclusao(b.diego, s, t2, "dois")
    assert "integrada" in await b.f.integrar_tarefa(b.sofia, s, t2)
    assert await b.integracao.commits_da_spec(s, "main") == [f"{t2}: Dois", "T-01: Um"]


async def test_descartar_recomeca_do_que_foi_integrado(bancada: Bancada) -> None:
    b = bancada
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="descartar")
    assert not (pasta / "dois.py").exists() and (pasta / "um.py").exists()
    with pytest.raises(Recusa, match="'manter' ou 'descartar'"):
        await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="talvez")
