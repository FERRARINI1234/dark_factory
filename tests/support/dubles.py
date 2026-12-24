"""Dublês em memória das portas que o orquestrador e as ferramentas usam."""

from __future__ import annotations

from dark_factory.domain.models import Mensagem


class CorreioMemoria:
    """Correio que só guarda as mensagens entregues, na ordem."""

    def __init__(self) -> None:
        self.mensagens: list[Mensagem] = []

    def entregar(self, mensagem: Mensagem) -> None:
        self.mensagens.append(mensagem)


class FluxoNulo:
    """Fluxo de spec que não abre PR nem faz merge; só registra o que recebeu."""

    def __init__(self) -> None:
        self.mudancas: list[str] = []
        self.revisoes: list[tuple[str, bool, str]] = []

    async def apos_mudanca_de_tarefa(self, spec_id: str) -> None:
        self.mudancas.append(spec_id)

    async def apos_revisao_de_pr(self, spec_id: str, aprovado: bool, comentarios: str) -> None:
        self.revisoes.append((spec_id, aprovado, comentarios))

    async def apos_qa(self, spec_id: str, aprovado: bool, motivos: list[str], qa: str) -> list[str]:
        self.revisoes.append((spec_id, aprovado, "; ".join(motivos)))
        return []

    async def apos_decisao_do_dono(self, spec_id: str, aprovado: bool, motivos: list[str]) -> list[str]:
        self.revisoes.append((spec_id, aprovado, "; ".join(motivos)))
        return []

    async def verificar_host(self) -> None:
        return None
