"""Dublês em memória das portas que o orquestrador e as ferramentas usam."""

from __future__ import annotations

from dataclasses import dataclass, field

from dark_factory.domain.models import Mensagem, PullRequest
from dark_factory.host_svc.base import HostErro, HostPR, Issue, PedidoPR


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


@dataclass
class HostFalso:
    """Host de PR em memória: issues conhecidas, PRs e comentários registrados, e um erro opcional ao consultar o
    estado do PR. O resto (abrir, revisar, merge) vai para o host real, que mexe no git de verdade."""

    real: HostPR | None = None
    issues: dict[str, Issue] = field(default_factory=dict)
    erro_estado: HostErro | None = None
    estado_fixo: str | None = None
    erros_de_merge: list[HostErro] = field(default_factory=list)
    """Cada merge consome o primeiro erro da lista, se houver; vazia, o merge vai para o host real."""
    merge_bloqueado: bool = False
    pedidos: list[PedidoPR] = field(default_factory=list)
    comentarios: list[tuple[str, str]] = field(default_factory=list)
    nome: str = "falso"

    def _host(self) -> HostPR:
        assert self.real is not None, "HostFalso sem host real para delegar"
        return self.real

    async def ler_issue(self, numero: str) -> Issue:
        if numero not in self.issues:
            raise HostErro(f"issue {numero} não existe")
        return self.issues[numero]

    async def comentar_issue(self, numero: str, texto: str) -> None:
        self.comentarios.append((numero, texto))

    async def abrir_pr(self, pedido: PedidoPR) -> PullRequest:
        self.pedidos.append(pedido)
        return await self._host().abrir_pr(pedido)

    async def registrar_revisao(self, pr: PullRequest, aprovado: bool, comentarios: str) -> None:
        await self._host().registrar_revisao(pr, aprovado, comentarios)

    async def merge(self, pr: PullRequest) -> bool:
        if self.erros_de_merge:
            raise self.erros_de_merge.pop(0)
        if self.merge_bloqueado:
            return False
        return await self._host().merge(pr)

    async def estado(self, pr: PullRequest) -> str:
        if self.erro_estado is not None:
            raise self.erro_estado
        return self.estado_fixo or await self._host().estado(pr)
