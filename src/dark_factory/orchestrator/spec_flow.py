from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from dataclasses import replace

from dark_factory.brain.grafo import Cerebro
from dark_factory.brain.historico import Entrega, objetivo_da_spec, registrar_entrega
from dark_factory.brain.lint import verificar
from dark_factory.domain.models import Gate, Mensagem, Spec, StatusSpec, StatusTarefa, Tarefa, TipoMensagem
from dark_factory.domain.states import TransicaoInvalida, status_derivado_da_spec, validar_transicao_spec
from dark_factory.git_svc.integration import Integracao
from dark_factory.git_svc.worktrees import GitErro, Worktrees, git
from dark_factory.host_svc.base import HostErro, HostPR, PedidoPR
from dark_factory.mcp_server.tools import GATE_MERGE, QA_SMOKE, SINCRONIZACAO, Correio
from dark_factory.orchestrator.events import EventBus
from dark_factory.quality.gates import Gates, isolamento_de
from dark_factory.store.factory_store import FactoryStore, agora
from dark_factory.telemetry.linha_do_tempo import marcos_da_spec, publicar_commits

log = logging.getLogger(__name__)

REMETENTE = "dark_factory"


class DecisaoInvalida(ValueError):
    """A decisão do dono não cabe agora (modo de aprovação, status da spec ou motivo faltando)."""


class FluxoDeSpec:
    """Transições automáticas da spec: tarefas → concluída → PR → revisão do agente → merge → limpeza."""

    def __init__(
        self,
        store: FactoryStore,
        worktrees: Worktrees,
        host: HostPR,
        correio: Correio,
        eventos: EventBus,
        integracao: Integracao | None = None,
        gates: Gates | None = None,
    ):
        self.store = store
        self.worktrees = worktrees
        self.integracao = integracao or Integracao(worktrees)
        self.gates = gates or Gates(store.runtime, eventos, isolamento_de(store))
        self.host = host
        self.correio = correio
        self.eventos = eventos
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _lock(self, spec_id: str) -> asyncio.Lock:
        """Um lock por spec, qualquer que seja a caixa do id (o host e os eventos podem trazer minúsculas)."""
        return self._locks[spec_id.upper()]

    async def apos_mudanca_de_tarefa(self, spec_id: str) -> None:
        async with self._lock(spec_id):
            spec = self.store.obter_spec(spec_id)
            novo = status_derivado_da_spec(spec.status, self.store.listar_tarefas(spec_id))
            if novo is not spec.status:
                spec = self._mudar(spec, novo)
            if spec.status is StatusSpec.CONCLUIDA:
                await self._preparar_pr(spec)

    async def apos_revisao_de_pr(self, spec_id: str, aprovado: bool, comentarios: str) -> None:
        async with self._lock(spec_id):
            spec = self._no_status(spec_id, StatusSpec.EM_REVISAO)
            await self.host.registrar_revisao(spec.pr, aprovado, comentarios)
            if aprovado:
                spec = self._mudar(spec, StatusSpec.APROVADA)
                modo = self.store.carregar_fabrica_commitada().aprovacao
                if modo == "automatica":
                    await self._mergear(spec)
                    return
                self._mudar(spec, StatusSpec.AGUARDANDO_DONO)
                onde = (
                    "o merge é dele no host; a fábrica segue quando detectar"
                    if modo == "host"
                    else "ele aprova ou reprova pela UI, pela CLI ou pelo MCP"
                )
                self._avisar(spec.supervisor, spec, f"O revisor aprovou o PR da {spec.id}; aguardando o dono ({onde}).")
                return
            spec = self._mudar(self._mudar(spec, StatusSpec.MUDANCAS_PEDIDAS), StatusSpec.EM_ANDAMENTO)
            self._avisar(
                spec.dono or spec.supervisor,
                spec,
                f"O revisor pediu mudanças no PR da {spec.id}:\n\n{comentarios}\n\n"
                "Crie as tarefas de correção (criar_tarefa) e delegue. Quando todas terminarem, o PR é atualizado.",
            )

    async def apos_decisao_do_dono(self, spec_id: str, aprovado: bool, motivos: list[str]) -> list[str]:
        """Modo `dono`: aprovado, mergeia; reprovado, cada motivo vira uma tarefa e a spec volta a em_andamento."""
        motivos = [m.strip() for m in motivos if m.strip()]
        async with self._lock(spec_id):
            spec = self.store.obter_spec(spec_id)
            if self.store.carregar_fabrica_commitada().aprovacao != "dono":
                raise DecisaoInvalida("a fábrica não está no modo de aprovação 'dono'")
            if spec.status is not StatusSpec.AGUARDANDO_DONO:
                raise DecisaoInvalida(f"{spec_id} não aguarda o dono (status {spec.status.value})")
            if not aprovado and not motivos:
                raise DecisaoInvalida("reprovar exige ao menos um motivo")
            self.eventos.publicar(
                "aprovacao", spec=spec_id, decisao="aprovar" if aprovado else "reprovar", motivos=motivos
            )
            if aprovado:
                await self._mergear(spec)
                return []
            criadas = [self._tarefa_de_correcao(spec, m, "dono", "Dono") for m in motivos]
            spec = self._mudar(self._mudar(spec, StatusSpec.MUDANCAS_PEDIDAS), StatusSpec.EM_ANDAMENTO)
            lista = "\n".join(f"- {t}: {m}" for t, m in zip(criadas, motivos, strict=True))
            self._avisar(
                spec.dono or spec.supervisor,
                spec,
                f"O dono reprovou a {spec.id}. Tarefas de correção criadas, sem responsável:\n{lista}\n\n"
                "Delegue cada uma. Quando todas forem integradas, o PR é atualizado e volta à revisão.",
            )
            return criadas

    async def verificar_host(self) -> None:
        """Rodado pelo watchdog. Segue com a spec que ficou esperando algo fora da fábrica: o PR que o dono mergeou ou
        fechou no host (modo `host`), o merge que uma política do host segurou e o merge automático que falhou por
        erro do git ou do host (tenta de novo enquanto não houver tarefa de sistema aberta)."""
        modo = self.store.carregar_fabrica_commitada().aprovacao
        for resumo in self.store.listar_specs():
            async with self._lock(resumo.id):
                spec = self.store.obter_spec(resumo.id)  # relido dentro do lock
                if spec.status is StatusSpec.APROVADA and modo == "automatica" and not self._sistema_aberto(spec):
                    await self._mergear(spec)
                elif spec.status is StatusSpec.AGUARDANDO_POLITICA or (
                    spec.status is StatusSpec.AGUARDANDO_DONO and modo == "host"
                ):
                    await self._seguir_o_host(spec)

    def _no_status(self, spec_id: str, esperado: StatusSpec) -> Spec:
        """A spec relida dentro do lock: uma decisão repetida ou concorrente chega aqui depois da primeira."""
        spec = self.store.obter_spec(spec_id)
        if spec.status is not esperado:
            raise TransicaoInvalida(f"{spec_id} já não está em {esperado.value} (status {spec.status.value})")
        return spec

    def _sistema_aberto(self, spec: Spec) -> bool:
        return any(t.sistema and t.status is not StatusTarefa.DONE for t in self.store.listar_tarefas(spec.id))

    async def _seguir_o_host(self, spec: Spec) -> None:
        """O PR já está nas mãos do host: mergeado lá, conclui; fechado sem merge, arquiva."""
        try:
            estado = await self.host.estado(spec.pr)
        except HostErro as exc:
            self._avisar(spec.supervisor, spec, f"Não consegui consultar o PR da {spec.id}: {exc}")
            return
        if estado == "mergeado":
            await self._concluir_merge(spec, await self._entrega(spec, self.store.carregar_fabrica().branch_base))
        elif estado == "fechado":
            spec = self._mudar(replace(spec, pr=replace(spec.pr, status="fechado")), StatusSpec.ARQUIVADA)
            await self.worktrees.remover_spec(spec.id)
            self._avisar(spec.supervisor, spec, f"O PR da {spec.id} foi fechado sem merge no host; spec arquivada.")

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

    async def _sincronizar(self, spec: Spec) -> bool:
        """Atualiza a base e rebaseia a integração. Com conflito, abre a tarefa de sincronização e devolve False."""
        base = self.store.carregar_fabrica().branch_base
        await self.integracao.atualizar_base(base)
        r = await self.integracao.sincronizar_com_base(spec.id, base)
        if r.ok:
            if r.reescreveu:
                await self._publicar_retrato(spec.id, "sincronizado")
            return True
        pasta = self.worktrees.pasta(spec.id, "integracao")
        lista = "\n".join(f"- {c}" for c in r.conflitos)
        self._tarefa_de_sistema(
            spec,
            SINCRONIZACAO,
            "Sincronizar com a base",
            StatusTarefa.DOING,
            f"A base ({base}) andou e conflita com a spec. O rebase está parado em {pasta}.\n\n"
            f"Arquivos em conflito:\n{lista}\n\nResolva cada arquivo mantendo as duas intenções, rode os testes, "
            "faça git add e chame concluir_sincronizacao. Não use git rebase --abort.",
        )
        return False

    def _tarefa_de_sistema(self, spec: Spec, tipo: str, titulo: str, status: StatusTarefa, texto: str) -> None:
        supervisor = spec.supervisor or spec.dono
        tarefa = Tarefa(
            id=self.store.proximo_id_tarefa(spec.id),
            spec=spec.id,
            titulo=titulo,
            status=status,
            responsavel=supervisor if status is StatusTarefa.DOING else None,
            revisor=supervisor,
            criada_por=REMETENTE,
            sistema=tipo,
            corpo=f"## Descrição\n{texto}\n\n## Histórico\n",
        )
        self.store.salvar_tarefa(tarefa)
        self.store.commit(f"{spec.id}/{tarefa.id}: tarefa de sistema '{titulo}'")
        self.eventos.publicar("tarefa", spec=spec.id, tarefa=tarefa.id, status=status.value)
        self._mudar(spec, StatusSpec.EM_ANDAMENTO)
        self._avisar(supervisor, spec, f"[{spec.id} · {tarefa.id}] {titulo}\n\n{texto}")

    async def _gate_de_merge(self, spec: Spec) -> bool:
        """Roda o gate de merge na integração sincronizada. Falhou: abre a tarefa de correção e devolve False."""
        gate = self.store.carregar_fabrica_commitada().gates
        if gate is None or not gate.merge:
            return True
        r = await self.gates.rodar(gate, self.worktrees.pasta(spec.id, "integracao"), spec.id, "merge")
        if r.ok:
            return True
        self._tarefa_de_sistema(
            spec,
            GATE_MERGE,
            "Corrigir falha do gate de merge",
            StatusTarefa.TODO,
            "A branch da spec, sincronizada com a base, não passa no gate de merge. Delegue a correção "
            f"(delegar_tarefa com esta tarefa) ou corrija. Quando ela for integrada, o PR segue.\n\n{r.resumo()}",
        )
        return False

    async def _preparar_pr(self, spec: Spec) -> None:
        try:
            if not await self._sincronizar(spec) or not await self._gate_de_merge(spec):
                return
        except GitErro as exc:
            self._avisar(spec.supervisor, spec, f"Não consegui sincronizar a {spec.id} com a base: {exc}")
            return
        if await self._qa_liberou(spec):
            await self._abrir_pr(spec)

    async def _qa_liberou(self, spec: Spec) -> bool:
        """Sem QA configurado, libera. Só com `comando_qa`, ele é um gate antes do PR. Com a persona de QA, a spec
        vai para em_qa e ela decide (com a saída do comando, se houver); o PR espera a decisão."""
        fabrica = self.store.carregar_fabrica_commitada()
        if not fabrica.qa and not fabrica.comando_qa:
            return True
        integracao = self.worktrees.pasta(spec.id, "integracao")
        saida = ""
        if fabrica.comando_qa:
            timeout = fabrica.gates.timeout_s if fabrica.gates else Gate(fabrica.comando_qa).timeout_s
            r = await self.gates.rodar(Gate(fabrica.comando_qa, timeout), integracao, spec.id, "qa")
            if not fabrica.qa:
                if not r.ok:
                    self._tarefa_de_sistema(
                        spec,
                        QA_SMOKE,
                        "Corrigir falha do comando de QA",
                        StatusTarefa.TODO,
                        f"O comando de QA (`{fabrica.comando_qa}`) falhou na integração da spec. Delegue a correção "
                        f"ou corrija. Quando ela for integrada, o PR segue.\n\n{r.resumo()}",
                    )
                return r.ok
            saida = (
                f"\n\nSaída do comando de QA (`{fabrica.comando_qa}`): {'passou' if r.ok else 'FALHOU'}.\n{r.resumo()}"
            )
        self._mudar(spec, StatusSpec.EM_QA)
        self._avisar(
            fabrica.qa,
            spec,
            f"A {spec.id} ({spec.titulo}) está pronta para QA. O código integrado está em {integracao}. Leia a spec "
            "com ver_spec, confira cada critério de pronto exercitando o sistema (não só lendo o diff) e decida: "
            "qa_aprovar, ou qa_reprovar com um motivo por problema (cada motivo vira uma tarefa de correção)." + saida,
        )
        return False

    async def apos_qa(self, spec_id: str, aprovado: bool, motivos: list[str], qa: str) -> list[str]:
        """Aprovado: abre o PR. Reprovado: cada motivo vira uma tarefa e a spec volta a em_andamento. Devolve os ids
        das tarefas criadas."""
        async with self._lock(spec_id):
            spec = self._no_status(spec_id, StatusSpec.EM_QA)
            if aprovado:
                await self._abrir_pr(spec)
                return []
            criadas = [self._tarefa_de_correcao(spec, motivo, qa, "QA") for motivo in motivos]
            spec = self._mudar(spec, StatusSpec.EM_ANDAMENTO)
            lista = "\n".join(f"- {t}: {m}" for t, m in zip(criadas, motivos, strict=True))
            self._avisar(
                spec.dono or spec.supervisor,
                spec,
                f"O QA reprovou a {spec.id}. Tarefas de correção criadas, sem responsável:\n{lista}\n\n"
                "Delegue cada uma (delegar_tarefa). Quando todas forem integradas, a spec volta ao QA.",
            )
            return criadas

    def _tarefa_de_correcao(self, spec: Spec, motivo: str, autor: str, origem: str) -> str:
        supervisor = spec.dono or spec.supervisor
        tarefa = Tarefa(
            id=self.store.proximo_id_tarefa(spec.id),
            spec=spec.id,
            titulo=f"{origem}: {motivo.strip().splitlines()[0][:70]}",
            status=StatusTarefa.TODO,
            responsavel=None,
            revisor=supervisor,
            criada_por=autor,
            corpo=f"## Descrição\nReprovado por {origem}: {motivo.strip()}\n\n"
            f"## Critério de pronto\n{origem} aprova este ponto.\n\n## Histórico\n",
        )
        self.store.salvar_tarefa(tarefa)
        self.store.commit(f"{spec.id}/{tarefa.id}: correção pedida por {origem}")
        self.eventos.publicar(
            "tarefa", spec=spec.id, tarefa=tarefa.id, status=tarefa.status.value, acao="criada", titulo=tarefa.titulo
        )
        return tarefa.id

    async def _abrir_pr(self, spec: Spec) -> None:
        fabrica = self.store.carregar_fabrica()
        try:
            branch = await self.worktrees.publicar(spec.id)
            pr = spec.pr
            if not pr.url:
                commits = "\n".join(f"- {c}" for c in await self._commits(spec, fabrica.branch_base))
                corpo = f"{spec.corpo.strip()}\n\n## Tarefas (1 commit cada)\n{commits}\n\n🏭 Aberto pelo dark_factory"
                pedido = PedidoPR(branch, fabrica.branch_base, f"{spec.id}: {spec.titulo}", corpo, spec.issue)
                pr = await self.host.abrir_pr(pedido)
                await self._comentar_issue(
                    spec, f"O dark_factory abriu o PR {pr.url} para a {spec.id} ({spec.titulo})."
                )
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
            "(decisao = 'aprovar' ou 'pedir_mudancas', com comentários objetivos). Confira também que regra de "
            "negócio, decisão ou padrão novo ou alterado pela spec virou nota no cérebro (cerebro_buscar); se não "
            "virou, peça a mudança.",
        )

    async def _comentar_issue(self, spec: Spec, texto: str) -> None:
        """Avisa a issue de origem; uma falha aqui não impede o PR (o vínculo já vai no corpo do PR)."""
        if not spec.issue:
            return
        try:
            await self.host.comentar_issue(spec.issue, texto)
        except HostErro as exc:
            self._avisar(spec.supervisor, spec, f"Não consegui comentar na issue {spec.issue}: {exc}")

    async def _mergear(self, spec: Spec) -> None:
        """Atualiza, sincroniza se a base andou e mergeia. Erro do git ou do host deixa a spec como estava e avisa;
        o watchdog tenta de novo (`verificar_host`)."""
        base = self.store.carregar_fabrica().branch_base
        try:
            await self.integracao.atualizar_base(base)
            if await self.worktrees.base_avancou(spec.id, base):
                if not await self._sincronizar(spec) or not await self._gate_de_merge(spec):
                    return
                await self.worktrees.publicar(spec.id)
            entrega = await self._entrega(spec, base)
            mergeado = await self.host.merge(spec.pr)
        except (GitErro, HostErro, OSError) as exc:
            self._avisar(
                spec.supervisor, spec, f"O merge da {spec.id} falhou ({exc}); tento de novo em alguns minutos."
            )
            return
        if not mergeado:
            spec = self._mudar(spec, StatusSpec.AGUARDANDO_POLITICA)
            self._avisar(
                spec.supervisor,
                spec,
                f"PR da {spec.id} aprovado, mas uma política do host impediu o merge. Quando ele for mergeado no "
                "host, a fábrica conclui a spec.",
            )
            return
        await self._concluir_merge(spec, entrega)

    async def _concluir_merge(self, spec: Spec, entrega: Entrega) -> None:
        entrega = replace(entrega, merge_sha=await self._registrar_commits_do_merge(spec))
        spec = self._mudar(replace(spec, pr=replace(spec.pr, status="mergeado")), StatusSpec.MERGEADA)
        await self.worktrees.remover_spec(spec.id)
        spec = self._mudar(spec, StatusSpec.ARQUIVADA)
        sobre_cerebro = self._registrar_no_cerebro(spec, entrega)
        self._avisar(
            spec.supervisor, spec, f"{spec.id} mergeada e arquivada. Worktrees e branches removidos.{sobre_cerebro}"
        )

    async def _registrar_commits_do_merge(self, spec: Spec) -> str | None:
        """Retrato final dos commits, gravado antes de os worktrees sumirem, com o commit de merge da base quando dá
        para achá-lo (e o devolve). Nada aqui impede o merge: é registro."""
        base = self.store.carregar_fabrica().branch_base
        merge_sha = None
        try:
            await self.integracao.atualizar_base(base)
            merge_sha = await self.integracao.merge_da_base(spec.id, base)
        except Exception:
            log.warning("lineage: não achei o commit de merge da %s", spec.id, exc_info=True)
        await self._publicar_retrato(spec.id, "mergeado", merge_sha=merge_sha)
        return merge_sha

    async def _publicar_retrato(self, spec_id: str, acao: str, **extras: object) -> None:
        """Os commits da spec na integração, na linha do tempo. Falha não interrompe o fluxo: é registro."""
        try:
            commits = await self.integracao.registrados(spec_id)
        except Exception:
            log.warning("lineage: não li os commits da %s", spec_id, exc_info=True)
            return
        publicar_commits(self.eventos, spec_id, acao, commits, **extras)

    async def _entrega(self, spec: Spec, base: str) -> Entrega:
        pasta = self.worktrees.pasta(spec.id, "integracao")
        arquivos = (await git(pasta, "diff", "--name-only", f"{base}...HEAD")).split()
        tarefas = [f"{t.id} {t.titulo}" for t in self.store.listar_tarefas(spec.id) if not t.sistema]
        nomes = {p.uuid: p.nome for p in self.store.listar_personas()}
        marcos = marcos_da_spec(self.store.runtime, spec.id, nomes)
        return Entrega(
            spec.id,
            spec.titulo,
            objetivo_da_spec(spec.corpo),
            tarefas,
            arquivos,
            spec.pr.url,
            marcos,
            await self._commits_por_tarefa(spec.id),
        )

    async def _commits_por_tarefa(self, spec_id: str) -> dict[str, list[str]]:
        """O rastro para a nota do cérebro: tarefa → shas na integração. Falha não impede o merge: é registro."""
        try:
            commits = await self.integracao.registrados(spec_id)
        except Exception:
            log.warning("cérebro: não li os commits da %s", spec_id, exc_info=True)
            return {}
        por_tarefa: dict[str, list[str]] = {}
        for c in commits:
            if c.tarefa:
                por_tarefa.setdefault(c.tarefa, []).append(c.sha)
        return por_tarefa

    def _registrar_no_cerebro(self, spec: Spec, entrega: Entrega) -> str:
        """Nota de histórico da spec e pedido de curadoria. Devolve o que dizer ao Supervisor."""
        fabrica = self.store.carregar_fabrica()
        cerebro = Cerebro(self.store.raiz, fabrica.kbs_externas, fabrica.branch_base)
        try:
            nota, tocados = registrar_entrega(self.store.raiz, cerebro.recarregar(), entrega)
        except (OSError, ValueError) as exc:
            return f"\n\nNão consegui registrar a {spec.id} no cérebro: {exc}"
        self.store.commit(f"cerebro: histórico da {spec.id} ({len(tocados)} nó(s) tocado(s))")
        self.eventos.publicar("cerebro", acao="historico", no=nota, spec=spec.id)
        relatorio = verificar(cerebro.recarregar(), self.store.raiz / "repo", fabrica.branch_base)
        bibliotecaria = next(
            (p for p in self.store.listar_personas() if p.ativo and p.agente_base == "bibliotecaria"), None
        )
        if bibliotecaria:
            self._avisar(
                bibliotecaria.uuid,
                spec,
                f"A {spec.id} foi mergeada; o histórico está em `{nota}`. Rode cerebro_lacunas e cuide do que "
                "puder (habilidade cerebro-curar); o que só o dono sabe, pergunte a quem lhe chefia.",
            )
            return f"\n\nHistórico no cérebro: `{nota}`. A Bibliotecária vai fazer a curadoria."
        if relatorio.erros or relatorio.lacunas:
            return (
                f"\n\nHistórico no cérebro: `{nota}`. O cérebro tem {len(relatorio.erros)} erro(s) e "
                f"{relatorio.lacunas} lacuna(s): rode cerebro_lacunas quando puder."
            )
        return f"\n\nHistórico no cérebro: `{nota}`."
