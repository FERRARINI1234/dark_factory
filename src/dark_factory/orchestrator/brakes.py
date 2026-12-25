from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Brakes:
    """Pause/resume the factory and enforce the budget. While paused, no agent is woken up."""

    budget_usd: float | None = None
    paused: bool = False
    reason: str | None = None

    def pause(self, reason: str = "paused by the user") -> None:
        self.paused, self.reason = True, reason

    def resume(self) -> None:
        self.paused, self.reason = False, None

    def check_budget(self, total_cost: float) -> bool:
        """Pause the factory when the budget is reached. Return True if it has just paused."""
        if self.budget_usd is not None and total_cost >= self.budget_usd and not self.paused:
            self.pause(f"budget of US$ {self.budget_usd:.2f} reached")
            return True
        return False
