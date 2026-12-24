from __future__ import annotations

import contextlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.admin.service import AdminService, GestaoInvalida
from dark_factory.brain.ferramentas import FerramentasCerebro
from dark_factory.catalog.agents import AgenteNaoEncontrado
from dark_factory.domain.models import (
    Mensagem,
    Persona,
    Spec,
    StatusSpec,
    StatusTarefa,
    Tarefa,
    TipoMensagem,
    nome_do_worktree,
)
from dark_factory.domain.states import TransicaoInvalida
from dark_factory.git_svc.integration import Autor, Integracao, ResultadoIntegracao, Verificador
from dark_factory.git_svc.worktrees import GitErro, Worktrees
from dark_factory.host_svc.base import IssueInvalida, numero_de_issue
from dark_factory.orchestrator.events import EventBus
from dark_factory.orchestrator.ociosidade import protegidas, tem_tarefa_aberta
from dark_factory.prompting.compose import habilidades_embutidas
from dark_factory.quality.gates import Gates, ResultadoGate, isolamento_de
from dark_factory.store.factory_store import SECOES_MEMORIA, FactoryStore, NaoEncontrado, agora
from dark_factory.telemetry.linha_do_tempo import publicar_commits

SINCRONIZACAO = "sincronizacao"
GATE_MERGE = "gate_merge"
QA_SMOKE = "qa_smoke"
SECAO_POR_NOME = dict(zip(("projeto", "preferencias", "aprendizados", "erros"), SECOES_MEMORIA, strict=True))
"""Nome curto (usado pela ferramenta) → título da seção em MEMORIA.md."""


class Correio(Protocol):
    def entregar(self, mensagem: Mensagem) -> None: ...


class FluxoSpec(Protocol):
    async def apos_mudanca_de_tarefa(self, spec_id: str) -> None: ...
    async def apos_revisao_de_pr(self, spec_id: str, aprovado: bool, comentarios: str) -> None: ...
    async def apos_qa(self, spec_id: str, aprovado: bool, motivos: list[str], qa: str) -> list[str]: ...
    async def apos_decisao_do_dono(self, spec_id: str, aprovado: bool, motivos: list[str]) -> list[str]: ...
    async def verificar_host(self) -> None: ...


class Recusa(ToolError):
    """Motivo devolvido ao LLM quando a ferramenta não pode ser executada."""


def _autor(p: Persona) -> Autor:
    return Autor(f"{p.nome} (dark_factory)", f"{p.uuid}@dark-factory.local")


class FerramentasFabrica:
    """Regras de negócio das ferramentas do MCP da fábrica. Cada método recebe a persona chamadora
    (resolvida pelo token da sessão) e devolve um texto para o LLM."""

    def __init__(
        self,
        store: FactoryStore,
        worktrees: Worktrees,
        integracao: Integracao,
        correio: Correio,
        fluxo: FluxoSpec,
        eventos: EventBus,
        gates: Gates | None = None,
        encerrar_sessao: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.store = store
        self.encerrar_sessao = encerrar_sessao
        self.worktrees = worktrees
        self.integracao = integracao
        self.correio = correio
        self.fluxo = fluxo
        self.eventos = eventos
        self.gates = gates or Gates(store.runtime, eventos, isolamento_de(store))
        self.admin = AdminService(store)
        self.cerebro = FerramentasCerebro(store, eventos)

    # ---------- apoio ----------
    def _persona(self, ref: str) -> Persona:
        alvo = ref.strip().lower()
        for p in self.store.listar_personas():
            if alvo in (p.uuid.lower(), p.nome.lower()):
                return p
        raise Recusa(f"Persona '{ref}' não existe.")

    def _subarvore(self, chefe: Persona) -> set[str]:
        todas = self.store.listar_personas()
        achados: set[str] = set()
        fronteira = [chefe.uuid]
        while fronteira:
            atual = fronteira.pop()
            for p in todas:
                if p.superior == atual and p.uuid not in achados:
                    achados.add(p.uuid)
                    fronteira.append(p.uuid)
        return achados

    def _spec(self, spec_id: str) -> Spec:
        try:
            return self.store.obter_spec(spec_id)
        except NaoEncontrado as exc:
            raise Recusa(f"Spec {spec_id} não existe.") from exc

    def _tarefa(self, spec_id: str, tarefa_id: str) -> Tarefa:
        try:
            return self.store.obter_tarefa(spec_id, tarefa_id)
        except NaoEncontrado as exc:
            raise Recusa(f"Tarefa {tarefa_id} não existe na {spec_id}.") from exc

    def _enviar(
        self,
        de: Persona,
        para: Persona,
        tipo: TipoMensagem,
        texto: str,
        spec: str | None = None,
        tarefa: str | None = None,
        urgente: bool = False,
    ) -> None:
        msg = Mensagem(
            id=str(uuid.uuid4()),
            de=de.uuid,
            para=para.uuid,
            tipo=tipo,
            texto=texto,
            criada_em=agora(),
            urgente=urgente,
            spec=spec,
            tarefa=tarefa,
        )
        self.correio.entregar(msg)

    def _salvar_tarefa(self, tarefa: Tarefa, mensagem_commit: str, acao: str | None = None, **detalhes: str) -> None:
        """Grava, commita e publica. `acao` (criada, iniciada, concluida, devolvida, integrada...) alimenta a
        linha do tempo da spec e as métricas."""
        try:
            self.store.salvar_tarefa(tarefa)
        except TransicaoInvalida as exc:
            raise Recusa(str(exc)) from exc
        self.store.commit(mensagem_commit)
        self.eventos.publicar(
            "tarefa",
            spec=tarefa.spec,
            tarefa=tarefa.id,
            status=tarefa.status.value,
            acao=acao,
            responsavel=tarefa.responsavel,
            titulo=tarefa.titulo,
            **detalhes,
        )

    # ---------- equipe ----------
    def ver_minha_equipe(self, ch: Persona) -> str:
        chefe = self.store.obter_persona(ch.superior) if ch.superior else None
        linhas = [
            f"Você: {ch.nome} ({ch.funcao})",
            f"Chefe: {chefe.nome} ({chefe.funcao})" if chefe else "Chefe: nenhum",
        ]
        subs = self.admin.subordinados(ch.uuid)
        linhas.append("Subordinados:" + ("" if subs else " nenhum"))
        for s in subs:
            linhas.append(
                f"- {s.nome} ({s.funcao}, {s.provedor.value}/{s.modelo}) · skills: {', '.join(s.skills) or '—'} "
                f"· MCPs: {', '.join(s.mcps) or '—'}"
            )
        pares = [
            p for p in self.store.listar_personas() if p.superior == ch.superior and p.uuid != ch.uuid and ch.superior
        ]
        if pares:
            linhas.append("Colegas: " + ", ".join(f"{p.nome} ({p.funcao})" for p in pares))
        if subs:
            fabrica = self.store.carregar_fabrica()
            linhas.append(
                "Catálogo da fábrica para designar_habilidades · MCPs: "
                f"{', '.join(sorted(fabrica.mcps_disponiveis)) or '— (nenhum configurado)'} · skills: "
                f"{', '.join(fabrica.skills_disponiveis) or 'livres'}"
            )
        return "\n".join(linhas)

    def ver_spec(self, ch: Persona, spec_id: str) -> str:
        spec = self._spec(spec_id)
        tarefas = self.store.listar_tarefas(spec.id)
        linhas = [f"{spec.id} — {spec.titulo} [{spec.status.value}]", spec.corpo.strip(), "", "Tarefas:"]
        for t in tarefas:
            resp = self.store.obter_persona(t.responsavel).nome if t.responsavel else "sem responsável"
            extra = " (aguardando revisão)" if t.aguardando_revisao else ""
            linhas.append(f"- {t.id} [{t.status.value}{extra}] {t.titulo} — {resp}")
        return "\n".join(linhas)

    def ver_tarefa(self, ch: Persona, spec_id: str, tarefa_id: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        return f"{t.id} [{t.status.value}] {t.titulo}\nResponsável: {t.responsavel}\nRevisor: {t.revisor}\n\n{t.corpo}"

    # ---------- specs e tarefas ----------
    def criar_spec(
        self,
        ch: Persona,
        titulo: str,
        demanda: str,
        objetivo: str,
        definicao_de_pronto: str,
        issue: str | None = None,
    ) -> str:
        if ch.superior and not self.admin.subordinados(ch.uuid):
            raise Recusa("Só o Supervisor ou quem tem subordinados cria specs.")
        try:
            numero = numero_de_issue(issue)
        except IssueInvalida as exc:
            raise Recusa(str(exc)) from exc
        spec_id = self.store.proximo_id_spec()
        corpo = f"## Demanda\n{demanda}\n\n## Objetivo\n{objetivo}\n\n## Definição de pronto\n{definicao_de_pronto}\n"
        fabrica = self.store.carregar_fabrica()
        spec = Spec(
            id=spec_id,
            titulo=titulo,
            status=StatusSpec.EM_ANDAMENTO,
            supervisor=fabrica.supervisor,
            dono=ch.uuid,
            criada_em=agora(),
            pasta=FactoryStore.pasta_para_spec(spec_id, titulo),
            corpo=corpo,
            issue=numero,
        )
        self.store.salvar_spec(spec)
        self.store.commit(f"{spec_id}: cria spec '{titulo}'")
        self.eventos.publicar("spec", spec=spec_id, status=spec.status.value)
        return f"Spec {spec_id} criada. Agora crie as tarefas com criar_tarefa."

    def criar_tarefa(
        self,
        ch: Persona,
        spec_id: str,
        titulo: str,
        descricao: str,
        definicao_de_pronto: str,
        responsavel: str | None = None,
        depende_de: list[str] | None = None,
    ) -> str:
        spec = self._spec(spec_id)
        if not self.admin.subordinados(ch.uuid):
            raise Recusa("Só quem tem subordinados cria tarefas.")
        resp = self._persona(responsavel) if responsavel else None
        if resp and resp.uuid not in self._subarvore(ch):
            raise Recusa(f"{resp.nome} não está abaixo de você na hierarquia.")
        tarefa = Tarefa(
            id=self.store.proximo_id_tarefa(spec.id),
            spec=spec.id,
            titulo=titulo,
            status=StatusTarefa.TODO,
            responsavel=resp.uuid if resp else None,
            revisor=resp.superior if resp else None,
            criada_por=ch.uuid,
            depende_de=tuple(depende_de or ()),
            corpo=f"## Descrição\n{descricao}\n\n## Critério de pronto\n{definicao_de_pronto}\n\n## Histórico\n",
        )
        self._salvar_tarefa(tarefa, f"{spec.id}/{tarefa.id}: cria tarefa '{titulo}'", "criada")
        return f"Tarefa {tarefa.id} criada em todo/."

    def delegar_tarefa(
        self, ch: Persona, para: str, texto: str, spec_id: str | None = None, tarefa_id: str | None = None
    ) -> str:
        destino = self._persona(para)
        if destino.superior != ch.uuid:
            raise Recusa(f"{destino.nome} não é seu subordinado direto.")
        if tarefa_id:
            if not spec_id:
                raise Recusa("Informe spec_id junto com tarefa_id.")
            t = self._tarefa(spec_id, tarefa_id)
            self._salvar_tarefa(
                replace(t, responsavel=destino.uuid, revisor=ch.uuid),
                f"{spec_id}/{tarefa_id}: responsável {destino.nome}",
            )
        self._enviar(ch, destino, TipoMensagem.DELEGACAO, texto, spec=spec_id, tarefa=tarefa_id)
        return f"Delegado a {destino.nome}."

    def mandar_mensagem(self, ch: Persona, para: str, texto: str, urgente: bool = False) -> str:
        destino = self._persona(para)
        permitido = (
            destino.superior == ch.uuid
            or ch.superior == destino.uuid
            or (ch.superior and destino.superior == ch.superior)
        )
        if not permitido:
            raise Recusa(
                "Você só fala com seu chefe, seus subordinados diretos e colegas do mesmo chefe; "
                f"{destino.nome} não é nenhum deles."
            )
        self._enviar(ch, destino, TipoMensagem.MENSAGEM, texto, urgente=urgente)
        return f"Mensagem enviada a {destino.nome}."

    async def iniciar_tarefa(
        self, ch: Persona, spec_id: str, tarefa_id: str, trabalho_existente: str | None = None
    ) -> str:
        if trabalho_existente not in (None, "manter", "descartar"):
            raise Recusa("trabalho_existente deve ser 'manter' ou 'descartar'.")
        t = self._tarefa(spec_id, tarefa_id)
        if t.responsavel != ch.uuid:
            raise Recusa(f"{tarefa_id} não é sua.")
        if t.sistema == SINCRONIZACAO:
            raise Recusa(
                f"{tarefa_id} é a sincronização com a base: resolva os conflitos e chame concluir_sincronizacao."
            )
        if await self.worktrees.rebase_em_andamento(spec_id):
            raise Recusa(f"A {spec_id} está sincronizando com a base; aguarde o Supervisor concluir.")
        retomando = t.status is StatusTarefa.DOING
        if t.status is StatusTarefa.TODO and trabalho_existente is None:
            pendente = await self.integracao.trabalho_pendente(spec_id, _nome_wt(ch))
            if pendente:
                pasta = self.worktrees.pasta(spec_id, _nome_wt(ch))
                lista = "\n".join(f"- {x}" for x in pendente[:20])
                raise Recusa(
                    f"Seu worktree {pasta} tem trabalho que ainda não foi integrado:\n{lista}\n\n"
                    f"Nada foi apagado. Chame iniciar_tarefa de novo com trabalho_existente='manter' para usar esse "
                    "trabalho nesta tarefa, ou 'descartar' para recomeçar da integração atual. Da próxima vez, chame "
                    "iniciar_tarefa antes de editar arquivos."
                )
        if t.status is StatusTarefa.TODO:
            self._salvar_tarefa(
                replace(t, status=StatusTarefa.DOING), f"{spec_id}/{tarefa_id}: iniciada por {ch.nome}", "iniciada"
            )
        elif not retomando:
            raise Recusa(f"{tarefa_id} está em {t.status.value}.")
        base = self.store.carregar_fabrica().branch_base
        # tarefa devolvida ou retomada: o trabalho já feito no worktree fica
        manter = retomando or trabalho_existente == "manter"
        pasta = await self.integracao.preparar_executor(spec_id, base, _nome_wt(ch), manter=manter)
        await self.fluxo.apos_mudanca_de_tarefa(spec_id)
        branch = self.worktrees.branch(spec_id, _nome_wt(ch))
        return f"Tarefa {tarefa_id} em andamento. Trabalhe em: {pasta} (branch {branch})."

    async def reportar_conclusao(self, ch: Persona, spec_id: str, tarefa_id: str, resumo: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.responsavel != ch.uuid or t.status is not StatusTarefa.DOING:
            raise Recusa(f"{tarefa_id} não está em andamento com você.")
        if t.sistema == SINCRONIZACAO:
            raise Recusa(f"{tarefa_id} termina com concluir_sincronizacao, não com reportar_conclusao.")
        if not t.revisor:
            raise Recusa(f"{tarefa_id} não tem revisor (você não tem chefe).")
        corpo = t.corpo.rstrip() + f"\n- {agora():%Y-%m-%d %H:%M} {ch.nome} concluiu: {resumo}\n"
        self._salvar_tarefa(
            replace(t, aguardando_revisao=True, corpo=corpo),
            f"{spec_id}/{tarefa_id}: concluída por {ch.nome}, aguardando revisão",
            "concluida",
        )
        revisor = self.store.obter_persona(t.revisor)
        branch = self.worktrees.branch(spec_id, _nome_wt(ch))
        texto = (
            f"{ch.nome} concluiu {tarefa_id} ({t.titulo}): {resumo}\n"
            f"Revise o diff da branch {branch} e chame integrar_tarefa ou devolver_tarefa."
        )
        self._enviar(ch, revisor, TipoMensagem.CONCLUSAO, texto, spec=spec_id, tarefa=tarefa_id)
        # depois do aviso ao revisor: um problema ao ler o git não pode deixar a tarefa esperando quem não soube dela
        if tentativa := await self.integracao.tentativa(spec_id, _nome_wt(ch)):
            publicar_commits(
                self.eventos, spec_id, "tentativa", [replace(tentativa, tarefa=tarefa_id)], tarefa=tarefa_id
            )
        return f"Conclusão reportada a {revisor.nome}."

    def devolver_tarefa(self, ch: Persona, spec_id: str, tarefa_id: str, motivo: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.revisor != ch.uuid or not t.aguardando_revisao:
            raise Recusa(f"{tarefa_id} não está aguardando a sua revisão.")
        self._salvar_tarefa(
            replace(t, aguardando_revisao=False),
            f"{spec_id}/{tarefa_id}: devolvida por {ch.nome}",
            "devolvida",
            por=ch.uuid,
            motivo=motivo,
        )
        assert t.responsavel
        self._enviar(
            ch,
            self.store.obter_persona(t.responsavel),
            TipoMensagem.MENSAGEM,
            f"{tarefa_id} devolvida: {motivo}",
            spec=spec_id,
            tarefa=tarefa_id,
        )
        return "Tarefa devolvida."

    async def bloquear_tarefa(self, ch: Persona, spec_id: str, tarefa_id: str, motivo: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.responsavel != ch.uuid:
            raise Recusa(f"{tarefa_id} não é sua.")
        self._salvar_tarefa(
            replace(t, status=StatusTarefa.BLOCK, bloqueio=motivo),
            f"{spec_id}/{tarefa_id}: bloqueada ({motivo})",
            "bloqueada",
            motivo=motivo,
        )
        if ch.superior:
            self._enviar(
                ch,
                self.store.obter_persona(ch.superior),
                TipoMensagem.MENSAGEM,
                f"{tarefa_id} bloqueada: {motivo}",
                spec=spec_id,
                tarefa=tarefa_id,
            )
        await self.fluxo.apos_mudanca_de_tarefa(spec_id)
        return "Tarefa bloqueada; seu chefe foi avisado."

    async def desbloquear_tarefa(self, ch: Persona, spec_id: str, tarefa_id: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.revisor != ch.uuid:
            raise Recusa(f"Só o chefe de quem executa {tarefa_id} desbloqueia.")
        self._salvar_tarefa(
            replace(t, status=StatusTarefa.DOING, bloqueio=None), f"{spec_id}/{tarefa_id}: desbloqueada"
        )
        if t.responsavel:
            self._enviar(
                ch,
                self.store.obter_persona(t.responsavel),
                TipoMensagem.MENSAGEM,
                f"{tarefa_id} desbloqueada; pode seguir.",
                spec=spec_id,
                tarefa=tarefa_id,
            )
        await self.fluxo.apos_mudanca_de_tarefa(spec_id)
        return "Tarefa desbloqueada."

    async def integrar_tarefa(self, ch: Persona, spec_id: str, tarefa_id: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.sistema == SINCRONIZACAO:
            raise Recusa(f"{tarefa_id} termina com concluir_sincronizacao.")
        if t.revisor != ch.uuid or not t.aguardando_revisao or not t.responsavel:
            raise Recusa(f"{tarefa_id} não está aguardando a sua revisão.")
        executor = self.store.obter_persona(t.responsavel)
        try:
            r = await self.integracao.integrar_tarefa(
                spec_id, t.id, t.titulo, _nome_wt(executor), _autor(ch), self._verificador(spec_id, t.id)
            )
        except GitErro as exc:
            raise Recusa(str(exc)) from exc
        return await self._apos_integracao(ch, t, executor, r)

    async def concluir_integracao(self, ch: Persona, spec_id: str, tarefa_id: str) -> str:
        t = self._tarefa(spec_id, tarefa_id)
        if t.revisor != ch.uuid or not t.responsavel:
            raise Recusa(f"{tarefa_id} não é revisada por você.")
        try:
            r = await self.integracao.concluir_integracao(
                spec_id, t.id, t.titulo, _autor(ch), self._verificador(spec_id, t.id)
            )
        except GitErro as exc:
            raise Recusa(str(exc)) from exc
        return await self._apos_integracao(ch, t, self.store.obter_persona(t.responsavel), r)

    def _verificador(self, spec_id: str, tarefa_id: str) -> Verificador | None:
        gate = self.store.carregar_fabrica_commitada().gates
        if gate is None or not gate.integracao:
            return None

        async def verificar(pasta: Path) -> ResultadoGate:
            return await self.gates.rodar(gate, pasta, spec_id, f"integracao-{tarefa_id}", tarefa_id)

        return verificar

    def _devolver_por_gate(self, ch: Persona, t: Tarefa, executor: Persona, gate: ResultadoGate) -> str:
        corpo = t.corpo.rstrip() + f"\n- {agora():%Y-%m-%d %H:%M} gate de integração falhou ({gate.log.name})\n"
        self._salvar_tarefa(
            replace(t, aguardando_revisao=False, corpo=corpo),
            f"{t.spec}/{t.id}: devolvida pelo gate de integração",
            "devolvida",
            por="gate",
            motivo="gate de integração falhou",
        )
        self._enviar(
            ch,
            executor,
            TipoMensagem.SISTEMA,
            f"{t.id} voltou para você: o gate de integração falhou com a sua mudança combinada à branch da spec. "
            f"Corrija no seu worktree {self.worktrees.pasta(t.spec, _nome_wt(executor))}, rode o gate e reporte "
            f"de novo com reportar_conclusao.\n\n"
            f"{gate.resumo()}",
            spec=t.spec,
            tarefa=t.id,
        )
        return f"Gate de integração falhou; {t.id} devolvida a {executor.nome} com a saída do gate. Nada foi integrado."

    async def _apos_integracao(self, ch: Persona, t: Tarefa, executor: Persona, r: ResultadoIntegracao) -> str:
        if r.gate is not None and not r.gate.ok:
            return self._devolver_por_gate(ch, t, executor, r.gate)
        if not r.ok:
            pasta = self.worktrees.pasta(t.spec, "integracao")
            return (
                f"Conflito ao integrar {t.id}: {', '.join(r.conflitos)}. Resolva em {pasta}, rode os testes, "
                "faça git add dos arquivos e chame concluir_integracao. Registre o aprendizado."
            )
        concluida = replace(t, status=StatusTarefa.DONE, commit=r.commit, aguardando_revisao=False)
        self._salvar_tarefa(concluida, f"{t.spec}/{t.id}: integrada ({(r.commit or '')[:8]})", "integrada", por=ch.uuid)
        if r.commit:
            with contextlib.suppress(Exception):
                publicar_commits(
                    self.eventos, t.spec, "integrado", [await self.integracao.descrever(t.spec, r.commit)], tarefa=t.id
                )
        self.store.acrescentar_historico(
            executor.uuid, f"{agora():%Y-%m-%d} · {t.spec} {t.id} {t.titulo} · ✓ · commit {(r.commit or '')[:8]}"
        )
        self.store.commit(f"{executor.nome}: histórico {t.id}")
        self._enviar(
            ch,
            executor,
            TipoMensagem.SISTEMA,
            f"{t.id} integrada no commit {(r.commit or '')[:8]}. Obrigado!",
            spec=t.spec,
            tarefa=t.id,
        )
        await self.fluxo.apos_mudanca_de_tarefa(t.spec)
        return f"{t.id} integrada: commit {r.commit}."

    async def concluir_sincronizacao(self, ch: Persona, spec_id: str) -> str:
        """Segue o rebase da integração na base depois que o chefe resolveu os conflitos (git add)."""
        abertas = [
            t
            for t in self.store.listar_tarefas(spec_id)
            if t.sistema == SINCRONIZACAO and t.status is StatusTarefa.DOING
        ]
        if not abertas:
            raise Recusa(f"A {spec_id} não tem sincronização com a base em aberto.")
        t = abertas[0]
        if t.responsavel != ch.uuid:
            raise Recusa(f"A sincronização da {spec_id} é responsabilidade de outra persona.")
        try:
            r = await self.integracao.continuar_sincronizacao(spec_id)
        except GitErro as exc:
            raise Recusa(str(exc)) from exc
        pasta = self.worktrees.pasta(spec_id, "integracao")
        if not r.ok:
            return (
                f"Ainda há conflitos em {pasta}: {', '.join(r.conflitos)}. Resolva, rode os testes, faça git add "
                "dos arquivos e chame concluir_sincronizacao de novo."
            )
        concluida = replace(t, status=StatusTarefa.DONE, commit=r.head)
        self._salvar_tarefa(concluida, f"{spec_id}/{t.id}: sincronizada com a base ({(r.head or '')[:8]})")
        with contextlib.suppress(Exception):  # registro do lineage: não pode quebrar a conclusão
            publicar_commits(self.eventos, spec_id, "sincronizado", await self.integracao.registrados(spec_id))
        await self.fluxo.apos_mudanca_de_tarefa(spec_id)
        return f"{spec_id} sincronizada com a base (HEAD {(r.head or '')[:8]}). O PR segue automaticamente."

    # ---------- personas ----------
    def criar_persona(
        self,
        ch: Persona,
        nome: str,
        funcao: str,
        provedor: str,
        modelo: str,
        agente_base: str,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        janela_contexto_max: int = 120_000,
        quem_sou: str = "",
    ) -> str:
        if not ch.pode_criar_personas:
            raise Recusa("Você não tem permissão para contratar personas.")
        if len(self.admin.subordinados(ch.uuid)) >= ch.max_subordinados:
            raise Recusa(f"Você já tem o máximo de {ch.max_subordinados} subordinados.")
        try:
            nova = self.admin.criar_persona(
                criado_por=ch.uuid,
                nome=nome,
                funcao=funcao,
                provedor=provedor,
                modelo=modelo,
                agente_base=agente_base,
                superior=ch.uuid,
                skills=skills or [],
                mcps=mcps or [],
                janela_contexto_max=janela_contexto_max,
                quem_sou=quem_sou,
            )
        except (GestaoInvalida, AgenteNaoEncontrado, ValueError) as exc:
            raise Recusa(f"Não foi possível criar: {exc}") from exc
        self.eventos.publicar("persona", persona=nova.uuid, acao="criada", por=ch.uuid)
        return f"{nova.nome} contratada ({nova.uuid}), subordinada a você."

    def designar_habilidades(
        self,
        ch: Persona,
        para: str,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        modo: str = "adicionar",
    ) -> str:
        """Chefe ajusta skills e MCPs de alguém abaixo dele na hierarquia."""
        destino = self._persona(para)
        if destino.uuid not in self._subarvore(ch):
            raise Recusa(f"{destino.nome} não está abaixo de você na hierarquia.")
        if modo not in ("adicionar", "remover", "substituir"):
            raise Recusa("modo deve ser 'adicionar', 'remover' ou 'substituir'.")
        fabrica = self.store.carregar_fabrica()
        pedidos_mcp, pedidas_skill = list(mcps or []), list(skills or [])
        if fabrica.mcps_disponiveis and modo != "remover":
            desconhecidos = [m for m in pedidos_mcp if m not in fabrica.mcps_disponiveis]
            if desconhecidos:
                raise Recusa(
                    f"MCPs fora do catálogo da fábrica: {', '.join(desconhecidos)}. "
                    f"Disponíveis: {', '.join(sorted(fabrica.mcps_disponiveis))}."
                )
        if fabrica.skills_disponiveis and modo != "remover":
            embutidas = habilidades_embutidas()
            desconhecidas = [k for k in pedidas_skill if k not in fabrica.skills_disponiveis and k not in embutidas]
            if desconhecidas:
                raise Recusa(
                    f"Skills fora do catálogo da fábrica: {', '.join(desconhecidas)}. "
                    f"Disponíveis: {', '.join(fabrica.skills_disponiveis)}."
                )

        def aplicar(atual: tuple[str, ...], pedido: list[str], informado: bool) -> list[str]:
            if not informado:
                return list(atual)
            if modo == "substituir":
                return list(dict.fromkeys(pedido))
            if modo == "remover":
                return [x for x in atual if x not in pedido]
            return list(dict.fromkeys([*atual, *pedido]))

        novas_skills = aplicar(destino.skills, pedidas_skill, skills is not None)
        novos_mcps = aplicar(destino.mcps, pedidos_mcp, mcps is not None)
        atualizado = self.admin.editar_persona(destino.uuid, skills=novas_skills, mcps=novos_mcps)
        self.eventos.publicar("persona", persona=destino.uuid, acao="habilidades", por=ch.uuid)
        resumo = f"skills: {', '.join(atualizado.skills) or '—'} · MCPs: {', '.join(atualizado.mcps) or '—'}"
        self._enviar(
            ch,
            destino,
            TipoMensagem.MENSAGEM,
            f"{ch.nome} ajustou suas habilidades ({resumo}). "
            "MCPs novos ficam disponíveis a partir da sua próxima sessão.",
        )
        return f"{atualizado.nome} agora tem {resumo}."

    # ---------- conhecimento ----------
    def registrar_aprendizado(self, ch: Persona, texto: str, geral: bool = False, secao: str = "aprendizados") -> str:
        if secao not in SECAO_POR_NOME:
            raise Recusa(f"secao deve ser uma de: {', '.join(SECAO_POR_NOME)}.")
        self.store.acrescentar_memoria(ch.uuid, texto, SECAO_POR_NOME[secao])
        if geral:
            self.store.promover_conhecimento(texto.split(".")[0][:60], texto, ch.nome)
        self.store.commit(f"{ch.nome}: aprendizado")
        return "Aprendizado registrado" + (" e promovido ao cérebro (cerebro/notas)." if geral else ".")

    def escrever_nota(self, ch: Persona, titulo: str, texto: str, spec_id: str | None = None) -> str:
        caminho = self.store.escrever_nota(titulo, f"{texto}\n\n— {ch.nome}", spec=spec_id)
        self.store.commit(f"nota: {titulo}")
        return f"Nota criada: {caminho.name}"

    def escrever_adr(self, ch: Persona, titulo: str, contexto: str, decisao: str, consequencias: str) -> str:
        caminho = self.store.escrever_adr(titulo, contexto, decisao, consequencias)
        self.store.commit(f"adr: {titulo}")
        return f"ADR criada: {caminho.name}"

    def reescrever_memoria(self, ch: Persona, texto: str) -> str:
        """A persona troca a própria memória pela versão consolidada (as quatro seções são mantidas)."""
        if len(texto.strip()) < 20:
            raise Recusa("A memória consolidada veio vazia: mande o texto inteiro, com as quatro seções.")
        linhas = self.store.reescrever_memoria(ch.uuid, texto)
        self.store.commit(f"{ch.nome}: memória consolidada ({linhas} linhas)")
        return f"Memória consolidada: {linhas} linhas."

    async def dispensar_persona(self, ch: Persona, persona: str, motivo: str) -> str:
        """Chefe dispensa alguém abaixo dele que não tem tarefa aberta: desativa (memória e arquivos ficam)."""
        destino = self._persona(persona)
        if destino.uuid not in self._subarvore(ch):
            raise Recusa(f"{destino.nome} não está abaixo de você na hierarquia.")
        if destino.uuid in protegidas(self.store.carregar_fabrica()):
            raise Recusa(
                f"{destino.nome} é o Supervisor, o revisor de PR ou o QA da fábrica e não pode ser dispensada."
            )
        if tem_tarefa_aberta(self.store, destino.uuid):
            raise Recusa(f"{destino.nome} tem tarefa aberta: reatribua ou conclua antes de dispensar.")
        if not motivo.strip():
            raise Recusa("Diga o motivo da dispensa.")
        self.store.salvar_persona(replace(destino, ativo=False))
        if self.encerrar_sessao:
            await self.encerrar_sessao(destino.uuid)
        self.store.commit(f"{ch.nome}: dispensa {destino.nome} ({motivo.strip()})")
        self.eventos.publicar("persona", persona=destino.uuid, acao="dispensada", por=ch.uuid, motivo=motivo.strip())
        return f"{destino.nome} dispensada. A memória e os arquivos ficam; o dono pode reativá-la."

    def ajustar_personalidade(self, ch: Persona, para: str, personalidade: str) -> str:
        """Chefe ajusta tom, valores, estilo e colaboração de alguém abaixo dele. Vale na próxima sessão."""
        destino = self._persona(para)
        if destino.uuid not in self._subarvore(ch):
            raise Recusa(f"{destino.nome} não está abaixo de você na hierarquia.")
        self.admin.editar_persona(destino.uuid, personalidade=personalidade)
        self.eventos.publicar("persona", persona=destino.uuid, acao="personalidade")
        return f"Personalidade de {destino.nome} ajustada; vale a partir da próxima sessão dela."

    def registrar_handoff(self, ch: Persona, texto: str) -> str:
        destino = self.store.runtime / "sessoes" / ch.uuid / "handoff.md"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
        self.eventos.publicar("handoff", persona=ch.uuid)
        return "Handoff registrado."

    # ---------- PR ----------
    async def revisar_pr(self, ch: Persona, spec_id: str, decisao: str, comentarios: str) -> str:
        fabrica = self.store.carregar_fabrica()
        if ch.uuid != fabrica.revisor_pr:
            raise Recusa("Só o revisor de PR da fábrica revisa PRs.")
        spec = self._spec(spec_id)
        if spec.status is not StatusSpec.EM_REVISAO:
            raise Recusa(f"{spec_id} não está em revisão (status {spec.status.value}).")
        if decisao not in ("aprovar", "pedir_mudancas"):
            raise Recusa("decisao deve ser 'aprovar' ou 'pedir_mudancas'.")
        self.eventos.publicar("revisao", spec=spec_id, decisao=decisao, revisor=ch.uuid, comentarios=comentarios)
        try:
            await self.fluxo.apos_revisao_de_pr(spec_id, decisao == "aprovar", comentarios)
        except TransicaoInvalida as exc:
            raise Recusa(str(exc)) from exc
        return "Revisão registrada."

    # ---------- QA ----------
    def _spec_em_qa(self, ch: Persona, spec_id: str) -> None:
        if ch.uuid != self.store.carregar_fabrica().qa:
            raise Recusa("Só a persona de QA da fábrica decide o QA.")
        spec = self._spec(spec_id)
        if spec.status is not StatusSpec.EM_QA:
            raise Recusa(f"{spec_id} não está em QA (status {spec.status.value}).")

    async def qa_aprovar(self, ch: Persona, spec_id: str, observacao: str = "") -> str:
        self._spec_em_qa(ch, spec_id)
        self.eventos.publicar("qa", spec=spec_id, decisao="aprovar", qa=ch.uuid, observacao=observacao)
        try:
            await self.fluxo.apos_qa(spec_id, True, [], ch.uuid)
        except TransicaoInvalida as exc:
            raise Recusa(str(exc)) from exc
        return "QA aprovado; o PR segue."

    async def qa_reprovar(self, ch: Persona, spec_id: str, motivos: list[str]) -> str:
        self._spec_em_qa(ch, spec_id)
        motivos = [m.strip() for m in motivos if m.strip()]
        if not motivos:
            raise Recusa("Reprovar exige ao menos um motivo (um por problema).")
        self.eventos.publicar("qa", spec=spec_id, decisao="reprovar", qa=ch.uuid, motivos=motivos)
        try:
            criadas = await self.fluxo.apos_qa(spec_id, False, motivos, ch.uuid)
        except TransicaoInvalida as exc:
            raise Recusa(str(exc)) from exc
        return f"QA reprovado; tarefas de correção: {', '.join(criadas) or '—'}."


def _nome_wt(p: Persona) -> str:
    return nome_do_worktree(p)
