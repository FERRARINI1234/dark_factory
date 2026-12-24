"""Teto de gasto por spec: ao atingir, só aquela spec para; as outras seguem.

O custo da spec é a soma dos spans dela (os turnos de quem trabalha numa tarefa da spec). Bloqueada, nenhuma
persona é acordada por mensagem dela: o agendador guarda essas mensagens em `.runtime/orcamento/<SPEC>.jsonl` e
as devolve às caixas quando o dono libera. Uma persona em turno termina o turno.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

from dark_factory.domain.models import Mensagem, StatusSpec, TipoMensagem
from dark_factory.orchestrator.events import EventBus, Evento
from dark_factory.orchestrator.mailbox import Mailbox
from dark_factory.store import jsonl_io
from dark_factory.store.codec import mensagem_de_dict, mensagem_para_dict
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora
from dark_factory.telemetry.index import Telemetria

ENCERRADAS = (StatusSpec.MERGEADA, StatusSpec.ARQUIVADA)


class OrcamentoInvalido(ValueError):
    pass


class Orcamento:
    def __init__(self, store: FactoryStore, telemetria: Telemetria, mailbox: Mailbox, eventos: EventBus) -> None:
        self.store = store
        self.telemetria = telemetria
        self.mailbox = mailbox
        self.eventos = eventos

    def bloqueada(self, spec_id: str | None) -> bool:
        if not spec_id:
            return False
        try:
            return self.store.obter_spec(spec_id).bloqueada_orcamento
        except NaoEncontrado:
            return False

    def ouvir(self, evento: Evento) -> None:
        """Fim de turno com custo: confere o teto de cada spec com gasto."""
        if evento.tipo == "persona" and evento.dados.get("custo_usd") is not None:
            self.verificar()

    def verificar(self) -> list[str]:
        teto = self.store.carregar_fabrica_commitada().teto_por_spec_usd
        if teto is None:
            return []
        bloqueadas = []
        for spec_id, custo in list(self.telemetria.custo_por_spec.items()):
            try:
                spec = self.store.obter_spec(spec_id)
            except NaoEncontrado:
                continue
            limite = teto + spec.teto_extra_usd
            if spec.bloqueada_orcamento or spec.status in ENCERRADAS or custo < limite:
                continue
            self.store.salvar_spec(replace(spec, bloqueada_orcamento=True))
            self.store.commit(f"{spec.id}: bloqueada pelo teto de gasto (US$ {custo:.2f} de US$ {limite:.2f})")
            self.eventos.publicar("orcamento", spec=spec.id, atingido=True, custo_usd=custo, teto_usd=limite)
            self._avisar(
                spec.dono or spec.supervisor,
                f"A {spec.id} atingiu o teto de gasto (US$ {custo:.2f} de US$ {limite:.2f}) e parou: mensagens dela "
                "ficam guardadas até o dono liberar (dark-factory spec liberar ou o botão no card). Não continue o "
                "trabalho dela; as outras specs seguem.",
            )
            bloqueadas.append(spec.id)
        return bloqueadas

    def reter(self, mensagem: Mensagem) -> None:
        jsonl_io.acrescentar(self._retidas(mensagem.spec or ""), mensagem_para_dict(mensagem))

    def liberar(self, spec_id: str, mais_usd: float) -> float:
        """Soma `mais_usd` ao teto da spec; abaixo do novo teto, desbloqueia e devolve as mensagens guardadas.
        Devolve o novo teto."""
        if mais_usd <= 0:
            raise OrcamentoInvalido("o valor a liberar precisa ser positivo")
        teto = self.store.carregar_fabrica_commitada().teto_por_spec_usd
        if teto is None:
            raise OrcamentoInvalido("a fábrica não tem teto_por_spec_usd")
        spec = self.store.obter_spec(spec_id)
        extra = spec.teto_extra_usd + mais_usd
        limite = teto + extra
        custo = self.telemetria.custo_por_spec.get(spec.id, 0.0)
        bloqueada = custo >= limite
        self.store.salvar_spec(replace(spec, teto_extra_usd=extra, bloqueada_orcamento=bloqueada))
        self.store.commit(f"{spec.id}: teto liberado em mais US$ {mais_usd:.2f} (agora US$ {limite:.2f})")
        if not bloqueada:
            self.eventos.publicar("orcamento", spec=spec.id, atingido=False, custo_usd=custo, teto_usd=limite)
            self._devolver(spec.id)
        return limite

    def _devolver(self, spec_id: str) -> None:
        arquivo = self._retidas(spec_id)
        guardadas = [mensagem_de_dict(m) for m in jsonl_io.ler(arquivo)]
        arquivo.unlink(missing_ok=True)
        for m in guardadas:
            self.mailbox.entregar(m)

    def _retidas(self, spec_id: str) -> Path:
        return self.store.runtime / "orcamento" / f"{spec_id.upper()}.jsonl"

    def _avisar(self, para: str | None, texto: str) -> None:
        if para:
            self.mailbox.entregar(
                Mensagem(
                    id=str(uuid.uuid4()),
                    de="dark_factory",
                    para=para,
                    tipo=TipoMensagem.SISTEMA,
                    texto=texto,
                    criada_em=agora(),
                )
            )
