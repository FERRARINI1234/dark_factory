"""Caminho antigo de `dark_factory.providers.isolamento`, mantido até a 0.8.0."""

from __future__ import annotations

import sys
import warnings

from dark_factory.providers import isolamento as _novo

warnings.warn("dark_factory.isolamento mudou para dark_factory.providers.isolamento", DeprecationWarning, stacklevel=2)
sys.modules[__name__] = _novo
