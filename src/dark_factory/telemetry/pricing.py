from __future__ import annotations

from collections.abc import Mapping

# USD por milhão de tokens: (entrada, saída, leitura de cache). Valores de referência, usados só quando o
# provedor não informa o custo; a fábrica pode sobrescrever em FACTORY.md (precos_usd_por_mtok).
PADRAO: dict[str, tuple[float, float, float]] = {
    "claude-haiku-5-5": (1.0, 5.0, 0.1),
    "claude-sonnet-5-6": (3.0, 15.0, 0.3),
    "claude-opus-5-6": (5.0, 25.0, 0.5),
    "claude-opus-5-5": (5.0, 25.0, 0.5),
}


def estimar(
    modelo: str,
    tokens_in: int,
    tokens_out: int,
    tokens_cache: int,
    sobrescritos: Mapping[str, Mapping[str, float]] | None = None,
) -> float:
    """sobrescritos: {modelo: {entrada, saida, cache}} em USD por milhão de tokens."""
    proprio = (sobrescritos or {}).get(modelo)
    if proprio:
        entrada, saida = proprio.get("entrada", 0.0), proprio.get("saida", 0.0)
        cache = proprio.get("cache", entrada / 10)
    elif modelo in PADRAO:
        entrada, saida, cache = PADRAO[modelo]
    else:
        return 0.0
    return (tokens_in * entrada + tokens_out * saida + tokens_cache * cache) / 1_000_000
