from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from dark_factory.mcp_server.tools import FluxoSpec
from dark_factory.orchestrator.ociosidade import Ociosidade
from dark_factory.orchestrator.supervisor import SupervisorSessoes

log = logging.getLogger(__name__)


async def vigiar_turnos(
    supervisor: SupervisorSessoes, ociosidade: Ociosidade | None = None, intervalo_s: float = 15.0
) -> None:
    """Laço do watchdog: a cada intervalo, confere os turnos em andamento e quem está sem tarefa."""
    while True:
        await asyncio.sleep(intervalo_s)
        agora = datetime.now().astimezone()
        try:
            await supervisor.verificar_turnos(agora)
            if ociosidade is not None:
                ociosidade.verificar(agora)
        except Exception:  # o watchdog não pode morrer; o erro fica no log do serve
            log.exception("watchdog dos turnos")


async def vigiar_host(fluxo: FluxoSpec, intervalo_s: float = 120.0) -> None:
    """De tempos em tempos, segue com as specs que esperam o host (veja `FluxoDeSpec.verificar_host`)."""
    while True:
        await asyncio.sleep(intervalo_s)
        try:
            await fluxo.verificar_host()
        except Exception:  # o watchdog não pode morrer; o erro fica no log do serve
            log.exception("watchdog do host")
