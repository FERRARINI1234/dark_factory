from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime

from dark_factory.orchestrator.ociosidade import Ociosidade
from dark_factory.orchestrator.supervisor import SupervisorSessoes


async def vigiar_turnos(
    supervisor: SupervisorSessoes, ociosidade: Ociosidade | None = None, intervalo_s: float = 15.0
) -> None:
    """Laço do watchdog: a cada intervalo, confere os turnos em andamento e quem está sem tarefa."""
    while True:
        await asyncio.sleep(intervalo_s)
        agora = datetime.now().astimezone()
        with contextlib.suppress(Exception):
            await supervisor.verificar_turnos(agora)
        if ociosidade is not None:
            with contextlib.suppress(Exception):
                ociosidade.verificar(agora)
