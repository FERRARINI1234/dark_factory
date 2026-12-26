from __future__ import annotations

from collections.abc import Callable

from dark_factory.domain.models import Provider
from dark_factory.providers.antigravity import AntigravityAdapter
from dark_factory.providers.base import ProviderAdapter
from dark_factory.providers.claude import ClaudeAdapter
from dark_factory.providers.cursor import CursorAdapter
from dark_factory.providers.opencode import OpenCodeAdapter

FACTORIES: dict[Provider, Callable[[], ProviderAdapter]] = {
    Provider.CLAUDE: ClaudeAdapter,
    Provider.CURSOR: CursorAdapter,
    Provider.OPENCODE: OpenCodeAdapter,
    Provider.ANTIGRAVITY: AntigravityAdapter,
}


def create_adapter(provider: Provider) -> ProviderAdapter:
    return FACTORIES[provider]()
