from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime

from dark_factory.orchestrator.supervisor import SupervisorSessoes


async def vigiar_turnos(supervisor: SupervisorSessoes, intervalo_s: float = 15.0) -> None:
    """Laço do watchdog: a cada intervalo, confere os turnos em andamento."""
    while True:
        await asyncio.sleep(intervalo_s)
        with contextlib.suppress(Exception):
            await supervisor.verificar_turnos(datetime.now().astimezone())
