from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Delays (s) between resumes of a crashed session; once they run out, the agent is stuck."""

    delays: tuple[float, ...] = (10, 60, 300)

    def next_one(self, attempt: int) -> float | None:
        """Delay before attempt number `attempt` (1, 2, ...); None when there are no attempts left."""
        return self.delays[attempt - 1] if 1 <= attempt <= len(self.delays) else None
