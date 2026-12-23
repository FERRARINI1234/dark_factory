from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PoliticaDeRetry:
    """Atrasos (s) entre as retomadas de uma sessão que caiu; esgotados, a persona fica travada."""

    atrasos: tuple[float, ...] = (10, 60, 300)

    def proximo(self, tentativa: int) -> float | None:
        """Atraso antes da tentativa número `tentativa` (1, 2, ...); None quando não há mais tentativas."""
        return self.atrasos[tentativa - 1] if 1 <= tentativa <= len(self.atrasos) else None
