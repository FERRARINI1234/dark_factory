from __future__ import annotations

from collections.abc import Callable

from dark_factory.domain.models import Provedor
from dark_factory.providers.base import ProviderAdapter
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.opencode import OpenCodeAdapter

FABRICAS: dict[Provedor, Callable[[], ProviderAdapter]] = {
    Provedor.CLAUDE: ClaudeAdapter,
    Provedor.CURSOR: CursorAdapter,
    Provedor.OPENCODE: OpenCodeAdapter,
}


def criar_adaptador(provedor: Provedor) -> ProviderAdapter:
    return FABRICAS[provedor]()
