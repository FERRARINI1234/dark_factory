from __future__ import annotations

from pathlib import Path

import pytest

from dark_factory.mcp_server.tools import Recusa, _nome_wt
from tests.bancada import Bancada
from tests.fakes import commitar


@pytest.fixture
async def b(tmp_path: Path, repo_remoto: Path) -> Bancada:
    return await Bancada.montar(tmp_path, repo_remoto)


async def _segunda_tarefa_com_sobra(b: Bancada) -> tuple[str, str, Path]:
    """Diego entrega a T-01; depois commita no worktree antes de iniciar a T-02 (o erro visto com o Cursor)."""
    s = b.spec("Pendente")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    t2 = b.tarefa(s, "Dois")
    pasta = b.worktrees.pasta(s, _nome_wt(b.diego))
    commitar(pasta, "dois.py", "dois = 2\n")
    return s, t2, pasta


async def test_integrado_nao_conta_como_pendente(b: Bancada) -> None:
    s = b.spec("Limpo")
    await b.executar(s, b.tarefa(s, "Um"), "um.py", "um = 1\n")
    t2 = b.tarefa(s, "Dois")
    assert await b.integracao.trabalho_pendente(s, _nome_wt(b.diego)) == []
    assert "em andamento" in await b.f.iniciar_tarefa(b.diego, s, t2)


async def test_iniciar_recusa_e_nao_apaga_trabalho_nao_integrado(b: Bancada) -> None:
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    with pytest.raises(Recusa, match=r"dois\.py") as exc:
        await b.f.iniciar_tarefa(b.diego, s, t2)
    assert "trabalho_existente='manter'" in str(exc.value)
    assert (pasta / "dois.py").exists()
    assert b.store.obter_tarefa(s, t2).status.value == "todo"

    (pasta / "rascunho.txt").write_text("x\n")
    with pytest.raises(Recusa, match=r"não commitado: rascunho\.txt"):
        await b.f.iniciar_tarefa(b.diego, s, t2)


async def test_manter_usa_o_trabalho_na_tarefa(b: Bancada) -> None:
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="manter")
    assert (pasta / "dois.py").exists()
    b.f.reportar_conclusao(b.diego, s, t2, "dois")
    assert "integrada" in await b.f.integrar_tarefa(b.sofia, s, t2)
    assert await b.integracao.commits_da_spec(s, "main") == [f"{t2}: Dois", "T-01: Um"]


async def test_descartar_recomeca_da_integracao(b: Bancada) -> None:
    s, t2, pasta = await _segunda_tarefa_com_sobra(b)
    await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="descartar")
    assert not (pasta / "dois.py").exists() and (pasta / "um.py").exists()
    with pytest.raises(Recusa, match="'manter' ou 'descartar'"):
        await b.f.iniciar_tarefa(b.diego, s, t2, trabalho_existente="talvez")
