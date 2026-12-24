from __future__ import annotations

import asyncio
import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from dark_factory.domain.models import Persona
from dark_factory.mcp_server.tools import FerramentasFabrica, Recusa

CABECALHO_TOKEN = "x-dark-factory-token"
Escopo = MutableMapping[str, Any]
ASGIApp = Callable[[Escopo, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]


class Tokens:
    """Um token por sessão de persona; o token na URL identifica quem está chamando."""

    def __init__(self) -> None:
        self._por_token: dict[str, str] = {}

    def emitir(self, persona_uuid: str) -> str:
        self.revogar_da_persona(persona_uuid)
        token = secrets.token_urlsafe(24)
        self._por_token[token] = persona_uuid
        return token

    def revogar_da_persona(self, persona_uuid: str) -> None:
        for token in [t for t, p in self._por_token.items() if p == persona_uuid]:
            del self._por_token[token]

    def persona(self, token: str | None) -> str | None:
        return self._por_token.get(token or "")


class TokenNaUrl:
    """Reescreve /mcp/<token>/... para /mcp e entrega o token num cabeçalho controlado pelo servidor."""

    def __init__(self, app: ASGIApp, prefixo: str = "/mcp") -> None:
        self.app = app
        self.prefixo = prefixo

    async def __call__(
        self, scope: Escopo, receive: Callable[[], Awaitable[Any]], send: Callable[[Any], Awaitable[None]]
    ) -> None:
        if scope["type"] == "http" and scope["path"].startswith(self.prefixo + "/"):
            resto = scope["path"][len(self.prefixo) + 1 :]
            token = resto.split("/", 1)[0]
            cabecalhos = [(k, v) for k, v in scope["headers"] if k.decode().lower() != CABECALHO_TOKEN]
            cabecalhos.append((CABECALHO_TOKEN.encode(), token.encode()))
            scope = {**scope, "path": self.prefixo, "raw_path": self.prefixo.encode(), "headers": cabecalhos}
        await self.app(scope, receive, send)


def criar_servidor_mcp(ferramentas: FerramentasFabrica, tokens: Tokens) -> MCPServer:
    mcp = MCPServer(
        "dark-factory",
        instructions="Ferramentas da fábrica: equipe, specs, tarefas, mensagens, integração, memória e PR.",
    )

    def quem(ctx: Context) -> Persona:
        uuid_persona = tokens.persona((ctx.headers or {}).get(CABECALHO_TOKEN))
        if not uuid_persona:
            raise Recusa("Sessão desconhecida ou encerrada.")
        return ferramentas.store.obter_persona(uuid_persona)

    f = ferramentas

    @mcp.tool()
    def ver_minha_equipe(ctx: Context) -> str:
        """Seu chefe, seus subordinados diretos e colegas."""
        return f.ver_minha_equipe(quem(ctx))

    @mcp.tool()
    def ver_spec(spec_id: str, ctx: Context) -> str:
        """Objetivo, definição de pronto e tarefas de uma spec."""
        return f.ver_spec(quem(ctx), spec_id)

    @mcp.tool()
    def ver_tarefa(spec_id: str, tarefa_id: str, ctx: Context) -> str:
        """Detalhes e histórico de uma tarefa."""
        return f.ver_tarefa(quem(ctx), spec_id, tarefa_id)

    @mcp.tool()
    def criar_spec(
        titulo: str, demanda: str, objetivo: str, definicao_de_pronto: str, ctx: Context, issue: str | None = None
    ) -> str:
        """Abre uma spec (1 spec = 1 PR) a partir de uma demanda. Se a demanda veio de uma issue, passe o número
        em `issue`: o PR da spec fecha a issue."""
        return f.criar_spec(quem(ctx), titulo, demanda, objetivo, definicao_de_pronto, issue)

    @mcp.tool()
    def criar_tarefa(
        spec_id: str,
        titulo: str,
        descricao: str,
        definicao_de_pronto: str,
        ctx: Context,
        responsavel: str | None = None,
        depende_de: list[str] | None = None,
    ) -> str:
        """Cria uma tarefa (1 tarefa = 1 commit) na spec; responsável pelo nome ou UUID."""
        return f.criar_tarefa(quem(ctx), spec_id, titulo, descricao, definicao_de_pronto, responsavel, depende_de)

    @mcp.tool()
    def delegar_tarefa(
        para: str, texto: str, ctx: Context, spec_id: str | None = None, tarefa_id: str | None = None
    ) -> str:
        """Delega trabalho a um subordinado direto (e o torna responsável pela tarefa, se informada)."""
        return f.delegar_tarefa(quem(ctx), para, texto, spec_id, tarefa_id)

    @mcp.tool()
    def mandar_mensagem(para: str, texto: str, ctx: Context, urgente: bool = False) -> str:
        """Mensagem para chefe, subordinado direto ou colega. Urgente interrompe o turno do destinatário."""
        return f.mandar_mensagem(quem(ctx), para, texto, urgente)

    @mcp.tool()
    async def iniciar_tarefa(spec_id: str, tarefa_id: str, ctx: Context, trabalho_existente: str | None = None) -> str:
        """Move sua tarefa para doing e prepara seu worktree a partir da integração atual. Chame ANTES de editar.
        Se o worktree tiver trabalho não integrado, a chamada é recusada e lista o que há; repita com
        trabalho_existente='manter' (usar esse trabalho) ou 'descartar' (recomeçar da integração)."""
        return await f.iniciar_tarefa(quem(ctx), spec_id, tarefa_id, trabalho_existente)

    @mcp.tool()
    async def reportar_conclusao(spec_id: str, tarefa_id: str, resumo: str, ctx: Context) -> str:
        """Avisa seu chefe que a tarefa está pronta para revisão e integração."""
        return await f.reportar_conclusao(quem(ctx), spec_id, tarefa_id, resumo)

    @mcp.tool()
    def devolver_tarefa(spec_id: str, tarefa_id: str, motivo: str, ctx: Context) -> str:
        """Revisor devolve a tarefa ao executor com o motivo."""
        return f.devolver_tarefa(quem(ctx), spec_id, tarefa_id, motivo)

    @mcp.tool()
    async def bloquear_tarefa(spec_id: str, tarefa_id: str, motivo: str, ctx: Context) -> str:
        """Marca sua tarefa como bloqueada e avisa seu chefe."""
        return await f.bloquear_tarefa(quem(ctx), spec_id, tarefa_id, motivo)

    @mcp.tool()
    async def desbloquear_tarefa(spec_id: str, tarefa_id: str, ctx: Context) -> str:
        """Chefe desbloqueia a tarefa de um subordinado."""
        return await f.desbloquear_tarefa(quem(ctx), spec_id, tarefa_id)

    @mcp.tool()
    async def integrar_tarefa(spec_id: str, tarefa_id: str, ctx: Context) -> str:
        """Revisor integra a tarefa: squash da branch do executor em 1 commit na branch da spec."""
        return await f.integrar_tarefa(quem(ctx), spec_id, tarefa_id)

    @mcp.tool()
    async def concluir_integracao(spec_id: str, tarefa_id: str, ctx: Context) -> str:
        """Depois de resolver um conflito de integração (git add feito), gera o commit da tarefa."""
        return await f.concluir_integracao(quem(ctx), spec_id, tarefa_id)

    @mcp.tool()
    def criar_persona(
        nome: str,
        funcao: str,
        provedor: str,
        modelo: str,
        agente_base: str,
        ctx: Context,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        janela_contexto_max: int = 120_000,
        quem_sou: str = "",
    ) -> str:
        """Contrata uma persona subordinada a você (exige permissão de criação)."""
        return f.criar_persona(
            quem(ctx), nome, funcao, provedor, modelo, agente_base, skills, mcps, janela_contexto_max, quem_sou
        )

    @mcp.tool()
    def designar_habilidades(
        para: str,
        ctx: Context,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        modo: str = "adicionar",
    ) -> str:
        """Chefe designa skills e MCPs a alguém abaixo dele conforme a necessidade da tarefa.
        modo: 'adicionar', 'remover' ou 'substituir'. MCPs vêm do catálogo da fábrica (ver_minha_equipe)."""
        return f.designar_habilidades(quem(ctx), para, skills, mcps, modo)

    @mcp.tool()
    async def concluir_sincronizacao(spec_id: str, ctx: Context) -> str:
        """Depois de resolver os conflitos da sincronização com a base (git add no worktree de integração),
        segue o rebase. Só para a tarefa de sistema 'Sincronizar com a base'."""
        return await f.concluir_sincronizacao(quem(ctx), spec_id)

    @mcp.tool()
    def registrar_aprendizado(texto: str, ctx: Context, geral: bool = False, secao: str = "aprendizados") -> str:
        """Grava uma linha na sua memória pessoal. secao: projeto (sobre o projeto), preferencias (do dono),
        aprendizados ou erros (a evitar). geral=true também a promove ao cérebro."""
        return f.registrar_aprendizado(quem(ctx), texto, geral, secao)

    @mcp.tool()
    def reescrever_memoria(texto: str, ctx: Context) -> str:
        """Troca a sua memória pela versão consolidada: funda repetidos, apague o que não vale mais e mantenha as
        seções Sobre o projeto, Preferências do dono, Aprendizados e Erros a evitar. O que vale para toda a
        equipe vai antes para o cérebro (cerebro_registrar)."""
        return f.reescrever_memoria(quem(ctx), texto)

    @mcp.tool()
    async def dispensar_persona(persona: str, motivo: str, ctx: Context) -> str:
        """Chefe: dispensa alguém abaixo de você que está sem tarefa (aguardando ordens). A persona é desativada;
        a memória e os arquivos ficam. Recusado para quem tem tarefa aberta, o Supervisor e o revisor de PR."""
        return await f.dispensar_persona(quem(ctx), persona, motivo)

    @mcp.tool()
    def ajustar_personalidade(persona: str, personalidade: str, ctx: Context) -> str:
        """Chefe: ajusta tom, valores, estilo de trabalho e colaboração de alguém abaixo de você."""
        return f.ajustar_personalidade(quem(ctx), persona, personalidade)

    @mcp.tool()
    def escrever_nota(titulo: str, texto: str, ctx: Context, spec_id: str | None = None) -> str:
        """Cria uma nota livre no cérebro (cerebro/notas). Para regra, padrão ou componente, use cerebro_registrar."""
        return f.escrever_nota(quem(ctx), titulo, texto, spec_id)

    @mcp.tool()
    def escrever_adr(titulo: str, contexto: str, decisao: str, consequencias: str, ctx: Context) -> str:
        """Registra uma decisão técnica (ADR) no cérebro, em arquitetura/decisoes."""
        return f.escrever_adr(quem(ctx), titulo, contexto, decisao, consequencias)

    # ---------- cérebro ----------
    @mcp.tool()
    def cerebro_buscar(pergunta: str, ctx: Context, tipo: str | None = None, regiao: str | None = None) -> str:
        """Busca no cérebro do projeto (negócio, arquitetura, padrões, operação, código, histórico, KBs externas
        e documentação do repositório). tipo: regra, entidade, componente, padrao...; regiao: negocio, kb:, repo..."""
        quem(ctx)
        return f.cerebro.buscar(pergunta, tipo, regiao)

    @mcp.tool()
    def cerebro_ler(no: str, ctx: Context) -> str:
        """Lê um nó do cérebro inteiro, com as relações de saída e de entrada."""
        quem(ctx)
        return f.cerebro.ler(no)

    @mcp.tool()
    def cerebro_vizinhos(no: str, ctx: Context, relacao: str | None = None, profundidade: int = 1) -> str:
        """O que está ligado a um nó (até 3 saltos), opcionalmente só por um tipo de relação."""
        quem(ctx)
        return f.cerebro.ver_vizinhos(no, relacao, profundidade)

    @mcp.tool()
    def cerebro_caminho(de: str, ate: str, ctx: Context) -> str:
        """Como dois nós se ligam: o caminho mais curto no grafo (ex.: de uma regra até um módulo)."""
        quem(ctx)
        return f.cerebro.ver_caminho(de, ate)

    @mcp.tool()
    def cerebro_contexto(tema: str, ctx: Context) -> str:
        """Pacote pronto sobre um tema: os nós mais relevantes e seus vizinhos. Use ANTES de começar uma tarefa."""
        quem(ctx)
        return f.cerebro.montar_contexto(tema)

    @mcp.tool()
    def cerebro_registrar(
        tipo: str,
        titulo: str,
        descricao: str,
        ctx: Context,
        corpo: str = "",
        relacoes: list[str] | None = None,
        fontes: list[str] | None = None,
        tags: list[str] | None = None,
        confianca: str = "verificada",
        no: str | None = None,
    ) -> str:
        """Cria ou atualiza uma nota do cérebro no lugar certo da taxonomia. relacoes: ["aplica_se_a
        negocio/entidades/pedido", ...]. fontes: de onde veio (repo:caminho#L10, spec:SPEC-1). Busque antes
        para não duplicar; uma ideia por nota; confianca: verificada | inferida | a_confirmar."""
        return f.cerebro.registrar(
            quem(ctx).nome,
            tipo,
            titulo,
            descricao,
            corpo,
            relacoes or [],
            fontes or [],
            tags or [],
            confianca,
            no,
        )

    @mcp.tool()
    def cerebro_lacunas(ctx: Context) -> str:
        """Saúde do cérebro: erros (links quebrados, vocabulário), contradições, notas cuja fonte mudou, notas a
        confirmar, órfãs e sem descrição. É a lista de trabalho da curadoria."""
        quem(ctx)
        return f.cerebro.lacunas()

    @mcp.tool()
    async def cerebro_mapear_codigo(ctx: Context) -> str:
        """Monta ou atualiza a região codigo/ do cérebro a partir do Graphify (se instalado): uma nota por módulo
        com o que ele define e de quem depende. Sem o Graphify, devolve como fazer pela habilidade."""
        autor = quem(ctx).nome
        return await asyncio.to_thread(f.cerebro.mapear_codigo, autor)

    @mcp.tool()
    def cerebro_ligar(de: str, relacao: str, ate: str, ctx: Context) -> str:
        """Acrescenta uma relação tipada entre dois nós existentes (a origem precisa ser do cérebro)."""
        return f.cerebro.ligar(quem(ctx).nome, de, relacao, ate)

    @mcp.tool()
    def registrar_handoff(texto: str, ctx: Context) -> str:
        """Resumo para a sua próxima sessão quando o contexto for renovado."""
        return f.registrar_handoff(quem(ctx), texto)

    @mcp.tool()
    async def revisar_pr(spec_id: str, decisao: str, comentarios: str, ctx: Context) -> str:
        """Revisor de PR: decisao = 'aprovar' ou 'pedir_mudancas'."""
        return await f.revisar_pr(quem(ctx), spec_id, decisao, comentarios)

    @mcp.tool()
    async def qa_aprovar(spec_id: str, ctx: Context, observacao: str = "") -> str:
        """QA: a spec em QA cumpre os critérios de pronto; o PR é aberto."""
        return await f.qa_aprovar(quem(ctx), spec_id, observacao)

    @mcp.tool()
    async def qa_reprovar(spec_id: str, motivos: list[str], ctx: Context) -> str:
        """QA: reprova a spec em QA. Um motivo por problema; cada um vira uma tarefa de correção."""
        return await f.qa_reprovar(quem(ctx), spec_id, motivos)

    return mcp


def app_mcp(mcp: MCPServer, prefixo: str = "/mcp") -> tuple[Starlette, TokenNaUrl]:
    """App Starlette do MCP e o wrapper que extrai o token da URL. O lifespan de quem monta precisa
    entrar em `mcp.session_manager.run()`."""
    seguranca = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    )
    app = mcp.streamable_http_app(streamable_http_path=prefixo, transport_security=seguranca)
    return app, TokenNaUrl(app, prefixo)
