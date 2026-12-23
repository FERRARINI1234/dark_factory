from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from dataclasses import replace

from dark_factory.domain.models import Mensagem, Spec, StatusSpec, TipoMensagem
from dark_factory.domain.states import status_derivado_da_spec, validar_transicao_spec
from dark_factory.git_svc.worktrees import GitErro, Worktrees, git
from dark_factory.host_svc.base import HostErro, HostPR, PedidoPR
from dark_factory.mcp_server.tools import Correio
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore, agora

REMETENTE = "dark_factory"


class FluxoDeSpec:
    """Transições automáticas da spec: tarefas → concluída → PR → revisão do agente → merge → limpeza."""

    def __init__(self, store: FactoryStore, worktrees: Worktrees, host: HostPR, correio: Correio, eventos: EventBus):
        self.store = store
        self.worktrees = worktrees
        self.host = host
        self.correio = correio
        self.eventos = eventos
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def apos_mudanca_de_tarefa(self, spec_id: str) -> None:
        async with self._locks[spec_id]:
            spec = self.store.obter_spec(spec_id)
            novo = status_derivado_da_spec(spec.status, self.store.listar_tarefas(spec_id))
            if novo is not spec.status:
                spec = self._mudar(spec, novo)
            if spec.status is StatusSpec.CONCLUIDA:
                await self._abrir_pr(spec)

    async def apos_revisao_de_pr(self, spec_id: str, aprovado: bool, comentarios: str) -> None:
        async with self._locks[spec_id]:
            spec = self.store.obter_spec(spec_id)
            await self.host.registrar_revisao(spec.pr, aprovado, comentarios)
            if aprovado:
                await self._mergear(self._mudar(spec, StatusSpec.APROVADA))
                return
            spec = self._mudar(self._mudar(spec, StatusSpec.MUDANCAS_PEDIDAS), StatusSpec.EM_ANDAMENTO)
            self._avisar(
                spec.dono or spec.supervisor,
                spec,
                f"O revisor pediu mudanças no PR da {spec.id}:\n\n{comentarios}\n\n"
                "Crie as tarefas de correção (criar_tarefa) e delegue. Quando todas terminarem, o PR é atualizado.",
            )

    def _mudar(self, spec: Spec, novo: StatusSpec) -> Spec:
        validar_transicao_spec(spec.status, novo)
        spec = replace(spec, status=novo)
        self.store.salvar_spec(spec)
        self.store.commit(f"{spec.id}: {novo.value}")
        self.eventos.publicar("spec", spec=spec.id, status=novo.value, pr=spec.pr.url)
        return spec

    def _avisar(self, para: str | None, spec: Spec, texto: str) -> None:
        if not para:
            return
        self.correio.entregar(
            Mensagem(
                id=str(uuid.uuid4()),
                de=REMETENTE,
                para=para,
                tipo=TipoMensagem.SISTEMA,
                texto=texto,
                criada_em=agora(),
                spec=spec.id,
            )
        )

    async def _commits(self, spec: Spec, base: str) -> list[str]:
        pasta = self.worktrees.pasta(spec.id, "integracao")
        saida = await git(pasta, "log", "--reverse", "--format=%s", f"{base}..HEAD")
        return saida.splitlines()

    async def _abrir_pr(self, spec: Spec) -> None:
        fabrica = self.store.carregar_fabrica()
        try:
            branch = await self.worktrees.publicar(spec.id)
            pr = spec.pr
            if not pr.url:
                commits = "\n".join(f"- {c}" for c in await self._commits(spec, fabrica.branch_base))
                corpo = f"{spec.corpo.strip()}\n\n## Tarefas (1 commit cada)\n{commits}\n\n🏭 Aberto pelo dark_factory"
                pr = await self.host.abrir_pr(PedidoPR(branch, fabrica.branch_base, f"{spec.id}: {spec.titulo}", corpo))
        except (GitErro, HostErro) as exc:
            self._avisar(spec.supervisor, spec, f"Não consegui abrir o PR da {spec.id}: {exc}")
            return
        spec = self._mudar(replace(spec, pr=replace(pr, status="aberto")), StatusSpec.PR_ABERTO)
        spec = self._mudar(spec, StatusSpec.EM_REVISAO)
        integracao = self.worktrees.pasta(spec.id, "integracao")
        self._avisar(
            fabrica.revisor_pr,
            spec,
            f"Revise o PR {pr.url} da {spec.id} ({spec.titulo}). O código está em {integracao} "
            f"(compare com `git diff {fabrica.branch_base}...HEAD`). Leia a spec com ver_spec e decida com revisar_pr "
            "(decisao = 'aprovar' ou 'pedir_mudancas', com comentários objetivos).",
        )

    async def _mergear(self, spec: Spec) -> None:
        if not await self.host.merge(spec.pr):
            spec = self._mudar(spec, StatusSpec.AGUARDANDO_POLITICA)
            self._avisar(spec.supervisor, spec, f"PR da {spec.id} aprovado, mas uma política do host impediu o merge.")
            return
        spec = self._mudar(replace(spec, pr=replace(spec.pr, status="mergeado")), StatusSpec.MERGEADA)
        await self.worktrees.remover_spec(spec.id)
        spec = self._mudar(spec, StatusSpec.ARQUIVADA)
        self._avisar(spec.supervisor, spec, f"{spec.id} mergeada e arquivada. Worktrees e branches removidos.")
