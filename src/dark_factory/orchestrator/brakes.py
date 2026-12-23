from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Freios:
    """Pausar/retomar a fábrica e teto de gasto. Pausada, nenhuma persona é acordada."""

    teto_usd: float | None = None
    pausada: bool = False
    motivo: str | None = None

    def pausar(self, motivo: str = "pausada pelo usuário") -> None:
        self.pausada, self.motivo = True, motivo

    def retomar(self) -> None:
        self.pausada, self.motivo = False, None

    def verificar_teto(self, custo_total: float) -> bool:
        """Pausa a fábrica ao atingir o teto. Devolve True se acabou de pausar."""
        if self.teto_usd is not None and custo_total >= self.teto_usd and not self.pausada:
            self.pausar(f"teto de gasto de US$ {self.teto_usd:.2f} atingido")
            return True
        return False
