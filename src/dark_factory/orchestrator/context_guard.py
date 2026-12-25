from __future__ import annotations

from dataclasses import dataclass

HANDOFF_REQUEST = (
    "[dark_factory] Your context window has reached {pct}% of the limit. Before going on, call the save_handoff "
    "tool with a summary for your next session: current task, what you have done, what is left, decisions and "
    "relevant files. Also save any learnings worth keeping. Then stop."
)
RESUMED = (
    "[dark_factory] Session renewed. Read the Continuation section of your context and pick up where you left off."
)


@dataclass(frozen=True, slots=True)
class ContextGuard:
    limit_pct: int = 80

    def percent(self, context: int, window_max: int) -> int:
        return round(100 * context / window_max) if window_max else 0

    def needs_renewal(self, context: int, window_max: int) -> bool:
        return self.percent(context, window_max) >= self.limit_pct

    def ask(self, context: int, window_max: int) -> str:
        return HANDOFF_REQUEST.format(pct=self.percent(context, window_max))
