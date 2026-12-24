from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from dark_factory.domain.models import Mensagem
from dark_factory.store import jsonl_io
from dark_factory.store.codec import mensagem_de_dict, mensagem_para_dict


class DestinatarioDesconhecido(ValueError):
    """Mensagem endereçada a um uuid que não é de nenhuma persona da fábrica."""


class Mailbox:
    """Caixa por persona em .runtime/caixas/<uuid>.jsonl; o cursor garante entrega exatamente uma vez."""

    def __init__(
        self,
        runtime: Path,
        ao_entregar: Callable[[Mensagem], None] | None = None,
        existe: Callable[[str], bool] | None = None,
    ) -> None:
        self.pasta = runtime / "caixas"
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.ao_entregar = ao_entregar
        self.existe = existe

    def _caixa(self, uuid: str) -> Path:
        return self.pasta / f"{uuid}.jsonl"

    def _cursor(self, uuid: str) -> Path:
        return self.pasta / f"{uuid}.cursor"

    def entregar(self, mensagem: Mensagem) -> None:
        """Recusa destinatário desconhecido aqui, com erro claro, antes que vire uma task órfã no agendador."""
        if self.existe is not None and not self.existe(mensagem.para):
            raise DestinatarioDesconhecido(f"Não há persona com o id '{mensagem.para}' para receber a mensagem.")
        jsonl_io.acrescentar(self._caixa(mensagem.para), mensagem_para_dict(mensagem))
        if self.ao_entregar:
            self.ao_entregar(mensagem)

    def pendentes(self, uuid: str) -> list[Mensagem]:
        lidas = int(self._cursor(uuid).read_text() or 0) if self._cursor(uuid).exists() else 0
        return [mensagem_de_dict(m) for m in list(jsonl_io.ler(self._caixa(uuid)))[lidas:]]

    def confirmar(self, uuid: str, quantidade: int) -> None:
        lidas = int(self._cursor(uuid).read_text() or 0) if self._cursor(uuid).exists() else 0
        self._cursor(uuid).write_text(str(lidas + quantidade))

    def historico(self, uuid: str) -> list[Mensagem]:
        return [mensagem_de_dict(m) for m in jsonl_io.ler(self._caixa(uuid))]
