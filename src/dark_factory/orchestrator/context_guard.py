from __future__ import annotations

from dataclasses import dataclass

PEDIDO_HANDOFF = (
    "[dark_factory] Sua janela de contexto chegou a {pct}% do limite. Antes de continuar, chame a ferramenta "
    "registrar_handoff com um resumo para a sua próxima sessão: tarefa atual, o que já fez, o que falta, decisões "
    "e arquivos relevantes. Registre também aprendizados que valham a pena. Depois disso, pare."
)
RETOMADA = "[dark_factory] Sessão renovada. Leia a seção Continuação do seu contexto e siga de onde parou."


@dataclass(frozen=True, slots=True)
class GuardaContexto:
    limite_pct: int = 80

    def percentual(self, contexto: int, janela_max: int) -> int:
        return round(100 * contexto / janela_max) if janela_max else 0

    def precisa_renovar(self, contexto: int, janela_max: int) -> bool:
        return self.percentual(contexto, janela_max) >= self.limite_pct

    def pedido(self, contexto: int, janela_max: int) -> str:
        return PEDIDO_HANDOFF.format(pct=self.percentual(contexto, janela_max))
