"""Gates: comandos de shell que a fábrica roda antes de integrar uma tarefa e antes do merge."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from dark_factory.domain.models import Gate
from dark_factory.orchestrator.events import EventBus
from dark_factory.quality.gates import LIMITE_FINAL, Gates, GatesEmCurso

pytestmark = pytest.mark.posix


async def test_gate_que_passa_grava_o_log_na_pasta_da_spec(tmp_path: Path) -> None:
    r = await Gates(tmp_path / ".runtime").rodar(Gate("echo tudo verde"), tmp_path, "SPEC-001", "merge")
    assert r.ok and r.codigo == 0 and "tudo verde" in r.final
    assert r.log.parent == tmp_path / ".runtime" / "gates" / "spec-001"


async def test_gate_que_falha_resume_so_o_final_da_saida_e_aponta_o_log(tmp_path: Path) -> None:
    comando = "for i in $(seq 1 500); do echo linha-$i; done; echo erro-final >&2; exit 3"
    r = await Gates(tmp_path).rodar(Gate(comando), tmp_path, "SPEC-001", "integracao-T-01")
    assert not r.ok and r.codigo == 3
    assert "erro-final" in r.final and "linha-1\n" not in r.final and len(r.final) <= LIMITE_FINAL
    assert "código 3" in r.resumo() and str(r.log) in r.resumo()


async def test_gate_que_estoura_o_prazo_mata_o_grupo_de_processos(tmp_path: Path) -> None:
    """`sleep 30 & sleep 30`: se só o shell morresse, o filho em segundo plano seguraria a saída por 30 s."""
    inicio = time.monotonic()
    r = await Gates(tmp_path).rodar(Gate("sleep 30 & sleep 30", timeout_s=1), tmp_path, "SPEC-001", "merge")
    assert not r.ok and r.codigo is None and time.monotonic() - inicio < 10
    assert "estourou 1 s" in r.resumo()


async def test_gate_avisa_quando_comeca_e_quando_termina(tmp_path: Path) -> None:
    bus, vistos = EventBus(), GatesEmCurso()
    tipos: list[str] = []
    bus.ouvir(lambda ev: tipos.append(ev.tipo))
    bus.ouvir(vistos.ouvir)
    gates = Gates(tmp_path, bus)
    rodando = asyncio.create_task(gates.rodar(Gate("sleep 0.5"), tmp_path, "SPEC-001", "integracao-T-01", "T-01"))
    await asyncio.sleep(0.2)
    assert vistos.agora() == {("SPEC-001", "T-01"): "integracao-T-01"}
    await rodando
    assert tipos == ["gate_inicio", "gate"] and vistos.agora() == {}


async def test_gate_que_quebra_ainda_avisa_o_fim(tmp_path: Path) -> None:
    """Sem o aviso de fim, o quadro mostraria o gate rodando até o serve reiniciar."""
    bus, vistos = EventBus(), GatesEmCurso()
    fins: list[dict[str, object]] = []
    bus.ouvir(vistos.ouvir)
    tipos: list[str] = []
    bus.ouvir(lambda ev: tipos.append(ev.tipo))
    bus.ouvir(lambda ev: fins.append(ev.dados) if ev.tipo == "gate_abortado" else None)
    gates = Gates(tmp_path, bus)
    with pytest.raises(FileNotFoundError):
        await gates.rodar(Gate("echo oi"), tmp_path / "nao-existe", "SPEC-001", "integracao-T-01", "T-01")
    assert vistos.agora() == {}
    # "gate_abortado", não "gate" com ok=False: não conta como falha para avisos nem para o histórico do cérebro
    assert tipos == ["gate_inicio", "gate_abortado"] and "FileNotFoundError" in str(fins[0]["erro"])


async def test_gate_cancelado_mata_o_processo(tmp_path: Path) -> None:
    """O serve parando cancela o gate: o processo não pode seguir órfão no worktree."""
    marca = tmp_path / "terminou"
    gates = Gates(tmp_path, EventBus())
    rodando = asyncio.create_task(
        gates.rodar(Gate(f"sleep 1 && touch {marca}"), tmp_path, "SPEC-001", "integracao-T-01", "T-01")
    )
    await asyncio.sleep(0.3)
    rodando.cancel()
    with pytest.raises(asyncio.CancelledError):
        await rodando
    await asyncio.sleep(1.2)
    assert not marca.exists()
