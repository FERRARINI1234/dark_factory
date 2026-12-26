from __future__ import annotations

from collections.abc import Mapping

# USD per million tokens: (input, output, cache read). Reference values, used only when the provider does not
# report the cost; the factory can override them in FACTORY.md (prices_usd_per_mtok).
DEFAULT: dict[str, tuple[float, float, float]] = {
    "claude-haiku-5-5": (1.0, 5.0, 0.1),
    "claude-sonnet-5-6": (3.0, 15.0, 0.3),
    "claude-opus-5-6": (5.0, 25.0, 0.5),
    "claude-opus-5-5": (5.0, 25.0, 0.5),
}

# Cursor CLI models validated with the factory (Cursor does not report cost in dollars).
CURSOR_VALIDATED = ("composer-2.5",)
# OpenCode models in provider/model format; OpenCode reports the cost of each step.
OPENCODE_SUGGESTED = ("anthropic/claude-haiku-5-5", "anthropic/claude-sonnet-5-6", "anthropic/claude-opus-5-6")
# Antigravity models (`agy models`); billed by the Google plan, no cost in dollars.
ANTIGRAVITY_SUGGESTED = tuple(
    f"{m}-{e}" for m in ("gemini-4-hydrogen", "gemini-helium") for e in ("low", "medium", "high")
)


def suggested_models(overwritten: Mapping[str, object] | None = None) -> dict[str, list[str]]:
    """Suggestions per provider for the forms: the models with a known price and those in FACTORY.md."""
    known = [*DEFAULT, *(overwritten or {})]
    claude = sorted({m for m in known if m.startswith("claude-")})
    others = [m for m in known if not m.startswith(("claude-", "gemini-")) and "/" not in m]
    cursor = sorted({*CURSOR_VALIDATED, *others})
    opencode = sorted({*OPENCODE_SUGGESTED, *(m for m in known if "/" in m)})
    antigravity = sorted({*ANTIGRAVITY_SUGGESTED, *(m for m in known if m.startswith("gemini-"))})
    return {"claude": claude, "cursor": cursor, "opencode": opencode, "antigravity": antigravity}


def estimate(
    model: str,
    tokens_in: int,
    tokens_out: int,
    tokens_cache: int,
    overwritten: Mapping[str, Mapping[str, float]] | None = None,
) -> float:
    """overwritten: {model: {input, output, cache}} in USD per million tokens."""
    own = (overwritten or {}).get(model)
    if own:
        input_price, output = own.get("input", 0.0), own.get("output", 0.0)
        cache = own.get("cache", input_price / 10)
    elif model in DEFAULT:
        input_price, output, cache = DEFAULT[model]
    else:
        return 0.0
    return (tokens_in * input_price + tokens_out * output + tokens_cache * cache) / 1_000_000
