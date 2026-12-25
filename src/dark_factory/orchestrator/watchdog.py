from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from dark_factory.mcp_server.tools import SpecFlowPort
from dark_factory.orchestrator.idle import Idleness
from dark_factory.orchestrator.supervisor import SessionSupervisor

log = logging.getLogger(__name__)


async def watch_turns(
    supervisor: SessionSupervisor, idleness: Idleness | None = None, interval_s: float = 15.0
) -> None:
    """Watchdog loop: every interval, check the turns in progress and who has no task."""
    while True:
        await asyncio.sleep(interval_s)
        now = datetime.now().astimezone()
        try:
            await supervisor.check_turns(now)
            if idleness is not None:
                idleness.check(now)
        except Exception:  # the watchdog must not die; the error goes to the serve log
            log.exception("turn watchdog")


async def watch_host(flow: SpecFlowPort, interval_s: float = 120.0) -> None:
    """Every so often, move on the specs that are waiting for the host (see `SpecFlow.check_host`)."""
    while True:
        await asyncio.sleep(interval_s)
        try:
            await flow.check_host()
        except Exception:  # the watchdog must not die; the error goes to the serve log
            log.exception("host watchdog")
