from __future__ import annotations

import asyncio
import secrets
import uuid
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver import Context

from dark_factory.admin.fabricas import criar_fabrica
from dark_factory.admin.lineage import ler_lineage, texto_do_lineage
from dark_factory.admin.modelos import aplicar_modelo
from dark_factory.admin.panorama import detalhe_spec, linha_do_tempo, panorama
from dark_factory.admin.quadro import ler_quadro, texto_do_quadro
from dark_factory.admin.relatorio import ler_relatorio, markdown_do_relatorio, periodo_de
from dark_factory.admin.service import AdminService, GestaoInvalida
from dark_factory.catalog.agents import AgenteNaoEncontrado, Catalogo
from dark_factory.domain.models import Mensagem, TipoMensagem
from dark_factory.host_svc import escolher_host
from dark_factory.host_svc.base import HostErro, IssueInvalida, numero_de_issue
from dark_factory.mcp_server.server import CABECALHO_TOKEN
from dark_factory.mcp_server.tools import Recusa
from dark_factory.orchestrator.orcamento import OrcamentoInvalido
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.orchestrator.spec_flow import DecisaoInvalida
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora
from dark_factory.telemetry.metricas import Metricas, intervalo, relatorio


def criar_mcp_admin(orq: Orquestrador, token: str) -> MCPServer:
    """MCP para o Claude Code do usuário gerenciar a fábrica conversando (personas, agentes, demandas)."""
    mcp = MCPServer(
        "dark-factory-admin", instructions="Administração do dark_factory: fábricas, personas, agentes e demandas."
    )
    admin = AdminService(orq.store)

    def autorizar(ctx: Context) -> None:
        recebido = (ctx.headers or {}).get(CABECALHO_TOKEN, "")
        if not secrets.compare_digest(recebido.encode(), token.encode()):
            raise Recusa("Token de administração inválido.")

    def persona_por_ref(ref: str) -> str:
        for p in orq.store.listar_personas():
            if ref.lower() in (p.uuid.lower(), p.nome.lower()):
                return p.uuid
        raise Recusa(f"Persona '{ref}' não existe.")

    def tratar(exc: Exception) -> Recusa:
        return Recusa(str(exc))

    @mcp.tool()
    def admin_listar_fabricas(ctx: Context) -> str:
        """Fábricas registradas nesta máquina."""
        autorizar(ctx)
        linhas = []
        for raiz in registry.carregar().fabricas:
            if (raiz / "FACTORY.md").exists():
                f = FactoryStore(raiz).carregar_fabrica()
                atual = " (servida agora)" if raiz == orq.store.raiz else ""
                linhas.append(f"- {f.nome}{atual}: {raiz} → {f.repo_alvo}")
        return "\n".join(linhas) or "Nenhuma fábrica registrada."

    @mcp.tool()
    async def admin_criar_fabrica(
        pasta: str, nome: str, repo_alvo: str, ctx: Context, branch_base: str = "main", modelo: str | None = None
    ) -> str:
        """Cria uma fábrica nova (pasta com git e a equipe). `modelo`: feature, bugfix ou refatoracao; sem ele, só o
        Supervisor e o Revisor de PR. Sirva com `dark-factory serve`."""
        autorizar(ctx)
        try:
            store = await criar_fabrica(Path(pasta), nome, repo_alvo, branch_base, modelo=modelo)
        except (FileExistsError, OSError, RuntimeError, GestaoInvalida) as exc:
            raise tratar(exc) from exc
        return f"Fábrica '{nome}' criada em {store.raiz}. Inicie com: dark-factory serve --fabrica {store.raiz}"

    @mcp.tool()
    def admin_aplicar_modelo(modelo: str, ctx: Context) -> str:
        """Aplica um modelo de equipe (feature, bugfix, refatoracao) à fábrica servida: contrata as personas e
        preenche os papéis (Supervisor, revisor de PR, QA) que estiverem vagos. Papel ocupado é mantido."""
        autorizar(ctx)
        try:
            contratadas = aplicar_modelo(orq.store, modelo)
        except GestaoInvalida as exc:
            raise tratar(exc) from exc
        nomes = ", ".join(f"{p.nome} ({p.funcao})" for p in contratadas) or "ninguém (papéis já ocupados)"
        return f"Modelo {modelo} aplicado. Contratadas: {nomes}."

    @mcp.tool()
    def admin_listar_personas(ctx: Context) -> str:
        """Personas da fábrica servida, com chefe, provedor e modelo."""
        autorizar(ctx)
        nomes = {p.uuid: p.nome for p in orq.store.listar_personas()}
        return "\n".join(
            f"- {p.nome} ({p.funcao}) · chefe {nomes.get(p.superior or '', '—')} · {p.provedor.value}/{p.modelo} · "
            f"agente {p.agente_base}{'' if p.ativo else ' · INATIVA'} · {p.uuid}"
            for p in orq.store.listar_personas()
        )

    @mcp.tool()
    def admin_criar_persona(
        nome: str,
        funcao: str,
        provedor: str,
        modelo: str,
        agente_base: str,
        ctx: Context,
        chefe: str | None = None,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        janela_contexto_max: int = 120_000,
        pode_criar_personas: bool = False,
        quem_sou: str = "",
        personalidade: str = "",
    ) -> str:
        """Contrata uma persona. agente_base = nome do catálogo ou caminho de um .md; chefe = nome ou UUID."""
        autorizar(ctx)
        try:
            p = admin.criar_persona(
                nome=nome,
                funcao=funcao,
                provedor=provedor,
                modelo=modelo,
                agente_base=agente_base,
                superior=persona_por_ref(chefe) if chefe else None,
                skills=skills or [],
                mcps=mcps or [],
                janela_contexto_max=janela_contexto_max,
                pode_criar_personas=pode_criar_personas,
                quem_sou=quem_sou,
                personalidade=personalidade,
            )
        except (GestaoInvalida, AgenteNaoEncontrado, ValueError) as exc:
            raise tratar(exc) from exc
        orq.eventos.publicar("persona", persona=p.uuid, acao="criada")
        return f"{p.nome} criada ({p.uuid})."

    @mcp.tool()
    def admin_editar_persona(
        persona: str,
        ctx: Context,
        funcao: str | None = None,
        provedor: str | None = None,
        modelo: str | None = None,
        agente_base: str | None = None,
        chefe: str | None = None,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        janela_contexto_max: int | None = None,
        pode_criar_personas: bool | None = None,
        quem_sou: str | None = None,
        personalidade: str | None = None,
    ) -> str:
        """Edita campos de uma persona (só os informados). A memória dela é preservada. personalidade = tom,
        valores, estilo de trabalho e colaboração."""
        autorizar(ctx)
        mudancas = {
            k: v
            for k, v in {
                "funcao": funcao,
                "provedor": provedor,
                "modelo": modelo,
                "agente_base": agente_base,
                "superior": persona_por_ref(chefe) if chefe else None,
                "skills": skills,
                "mcps": mcps,
                "janela_contexto_max": janela_contexto_max,
                "pode_criar_personas": pode_criar_personas,
                "quem_sou": quem_sou,
                "personalidade": personalidade,
            }.items()
            if v is not None
        }
        try:
            p = admin.editar_persona(persona_por_ref(persona), **mudancas)
        except (GestaoInvalida, AgenteNaoEncontrado, NaoEncontrado, ValueError) as exc:
            raise tratar(exc) from exc
        orq.eventos.publicar("persona", persona=p.uuid, acao="editada")
        return f"{p.nome} atualizada."

    @mcp.tool()
    async def admin_desativar_persona(persona: str, ctx: Context) -> str:
        """Desativa uma persona (encerra a sessão; arquivos e memória ficam)."""
        autorizar(ctx)
        uuid_p = persona_por_ref(persona)
        p = admin.editar_persona(uuid_p, ativo=False)
        await orq.supervisor.encerrar(uuid_p)
        orq.eventos.publicar("persona", persona=uuid_p, acao="desativada")
        return f"{p.nome} desativada."

    @mcp.tool()
    async def admin_retomar_persona(persona: str, ctx: Context) -> str:
        """Destrava uma persona travada (turno sem resposta ou provedor caindo) e retoma a sessão."""
        autorizar(ctx)
        uuid_p = persona_por_ref(persona)
        await orq.supervisor.retomar_persona(uuid_p)
        return f"{orq.store.obter_persona(uuid_p).nome} retomada."

    @mcp.tool()
    def admin_listar_agentes(ctx: Context) -> str:
        """Agentes-base disponíveis e quem usa cada um."""
        autorizar(ctx)
        personas = orq.store.listar_personas()
        linhas = []
        for a in Catalogo(orq.store.carregar_fabrica()).listar():
            usado = ", ".join(p.nome for p in Catalogo.usado_por(a, personas)) or "—"
            linhas.append(f"- {a.nome}: {a.descricao} · {a.origem} · usado por {usado}")
        return "\n".join(linhas)

    @mcp.tool()
    def admin_ver_agente(agente: str, ctx: Context) -> str:
        """Conteúdo .md de um agente-base (nome ou caminho)."""
        autorizar(ctx)
        try:
            a = Catalogo(orq.store.carregar_fabrica()).resolver(agente)
        except AgenteNaoEncontrado as exc:
            raise tratar(exc) from exc
        return f"Arquivo: {a.caminho}\n\n{a.texto}"

    @mcp.tool()
    def admin_editar_agente(agente: str, texto: str, ctx: Context) -> str:
        """Substitui o .md de um agente-base (com frontmatter). Afeta todas as personas que o usam."""
        autorizar(ctx)
        cat = Catalogo(orq.store.carregar_fabrica())
        try:
            a = cat.resolver(agente)
            usado = [p.nome for p in Catalogo.usado_por(a, orq.store.listar_personas())]
            cat.salvar_texto(a, texto)
        except (AgenteNaoEncontrado, ValueError) as exc:
            raise tratar(exc) from exc
        return f"{a.nome} salvo em {a.caminho}. Personas afetadas: {', '.join(usado) or 'nenhuma'}."

    @mcp.tool()
    def admin_associar_agente(persona: str, agente: str, ctx: Context, duplicar: bool = False) -> str:
        """Troca o agente-base de uma persona; duplicar=true cria uma cópia só para ela antes."""
        autorizar(ctx)
        cat = Catalogo(orq.store.carregar_fabrica())
        try:
            uuid_p = persona_por_ref(persona)
            a = cat.resolver(agente)
            if duplicar:
                a = cat.duplicar(a, orq.store.obter_persona(uuid_p).nome)
            admin.editar_persona(uuid_p, agente_base=a.nome)
        except (AgenteNaoEncontrado, GestaoInvalida, ValueError) as exc:
            raise tratar(exc) from exc
        return f"Persona agora usa o agente {a.nome}."

    @mcp.tool()
    async def registrar_demanda(
        titulo: str, texto: str, ctx: Context, prioridade: str = "normal", issue: str | None = None
    ) -> str:
        """Registra uma demanda de desenvolvimento; o Supervisor recebe e transforma em spec. Com `issue` (número
        da issue do GitHub ou do work item do Azure DevOps), o texto dela entra na demanda e o PR a fecha."""
        autorizar(ctx)
        try:
            numero = numero_de_issue(issue)
        except IssueInvalida as exc:
            return str(exc)
        aviso = ""
        if numero:
            try:
                lida = await escolher_host(orq.store.carregar_fabrica()).ler_issue(numero)
                texto = f"{texto}\n\nIssue {numero}: {lida.url}\n\n{lida.titulo}\n\n{lida.corpo}".strip()
            except HostErro as exc:
                aviso, numero = f" Não li a issue ({exc}); a demanda segue sem vínculo.", None
        d = admin.registrar_demanda(titulo, texto, origem="mcp-admin", prioridade=prioridade, issue=numero)
        orq.intake.entregar_pendentes()
        return f"Demanda registrada ({d.arquivo}) e entregue ao Supervisor.{aviso}"

    @mcp.tool()
    def admin_status(ctx: Context, todas_as_specs: bool = False) -> str:
        """Panorama da fábrica: situação, gasto, quem está trabalhando em quê, personas travadas, specs em
        aberto (com tarefas por status e PR) e demandas esperando. Comece por aqui."""
        autorizar(ctx)
        return panorama(orq.store, orq.ao_vivo(), todas_as_specs)

    @mcp.tool()
    async def admin_quadro(ctx: Context, so_andamento: bool = False) -> str:
        """Quadro de tarefas de todas as specs abertas, por coluna (A fazer, Em andamento, Bloqueada, Feita): quem
        está com cada tarefa, há quanto tempo, gate rodando, bloqueios e o que está parado (sem atividade da tarefa
        nem da persona dona além do limite da fábrica, ou com o responsável travado)."""
        autorizar(ctx)
        quadro = await asyncio.to_thread(ler_quadro, orq.store, orq.gates_em_curso.agora(), agora(), orq.em_turno())
        return texto_do_quadro(quadro.como_dict(), so_andamento)

    @mcp.tool()
    def admin_metricas(ctx: Context, desde: str | None = None) -> str:
        """Métricas por persona, modelo e provedor: tarefas concluídas, devoluções, aprovações do revisor, custo e
        tempo por tarefa e tokens. `desde`: 7d, 24h ou 30m (vazio = desde o começo)."""
        autorizar(ctx)
        try:
            corte = intervalo(desde)
        except ValueError as exc:
            raise Recusa(str(exc)) from exc
        return relatorio(Metricas(orq.store.runtime, orq.store.listar_personas()).calcular(corte))

    @mcp.tool()
    async def admin_relatorio(ctx: Context, periodo: str | None = "30d") -> str:
        """Relatório de entregas em Markdown: specs entregues no período (pela data do merge) e abertas, PRs abertos,
        mergeados e fechados sem merge, aprovação na 1ª revisão, mediana demanda → merge, custo, onde o tempo das
        specs vai e a tabela das specs entregues. `periodo`: 7d, 30d, 90d, uma data AAAA-MM-DD ou 'tudo'."""
        autorizar(ctx)
        try:
            janela = periodo_de(None if periodo in (None, "", "tudo") else periodo, None, agora())
        except ValueError as exc:
            raise Recusa(str(exc)) from exc
        dados = await asyncio.to_thread(ler_relatorio, orq.store, janela, agora())
        fabrica = await asyncio.to_thread(orq.store.carregar_fabrica)
        return markdown_do_relatorio(dados, fabrica.nome)

    @mcp.tool()
    async def admin_aprovar_spec(spec_id: str, decisao: str, ctx: Context, motivos: list[str] | None = None) -> str:
        """Modo de aprovação 'dono': decisao = 'aprovar' (a fábrica mergeia) ou 'reprovar' (cada motivo vira uma
        tarefa de correção e o PR volta à revisão quando elas forem integradas)."""
        autorizar(ctx)
        if decisao not in ("aprovar", "reprovar"):
            raise Recusa("decisao deve ser 'aprovar' ou 'reprovar'.")
        try:
            criadas = await orq.fluxo.apos_decisao_do_dono(spec_id.upper(), decisao == "aprovar", motivos or [])
        except (NaoEncontrado, DecisaoInvalida) as exc:
            raise tratar(exc) from exc
        status = orq.store.obter_spec(spec_id.upper()).status.value
        return f"{spec_id.upper()}: {status}." + (f" Tarefas de correção: {', '.join(criadas)}." if criadas else "")

    @mcp.tool()
    def admin_liberar_spec(spec_id: str, mais_usd: float, ctx: Context) -> str:
        """Soma `mais_usd` ao teto de gasto de uma spec bloqueada; abaixo do novo teto, ela volta a andar."""
        autorizar(ctx)
        try:
            teto = orq.orcamento.liberar(spec_id.upper(), mais_usd)
        except (NaoEncontrado, OrcamentoInvalido) as exc:
            raise tratar(exc) from exc
        bloqueada = orq.store.obter_spec(spec_id.upper()).bloqueada_orcamento
        return f"{spec_id.upper()}: teto agora US$ {teto:.2f}; {'continua bloqueada' if bloqueada else 'liberada'}."

    @mcp.tool()
    def admin_ver_spec(spec_id: str, ctx: Context) -> str:
        """Tarefas de uma spec (ex.: SPEC-003): status, responsável, bloqueios, revisão pendente e commits, e a linha
        do tempo (tarefas, gates, devoluções, QA, PR, revisão, merge e travamentos, com o custo acumulado)."""
        autorizar(ctx)
        try:
            return detalhe_spec(orq.store, spec_id.upper()) + "\n\n" + linha_do_tempo(orq.store, spec_id.upper())
        except NaoEncontrado as exc:
            raise Recusa(f"A spec {spec_id} não existe.") from exc

    @mcp.tool()
    async def admin_lineage_spec(spec_id: str, ctx: Context) -> str:
        """Lineage de uma spec (ex.: SPEC-012), da demanda ao merge: números (tarefas, commits com linhas + e -,
        devoluções, gates, revisões, duração e custo com a tarefa que mais gastou), o caminho em etapas, cada tarefa
        com o que aconteceu nela e os commits, inclusive os substituídos (tentativa devolvida, reescrito na
        sincronização). Útil para escrever o histórico de uma entrega."""
        autorizar(ctx)
        try:
            return texto_do_lineage(await asyncio.to_thread(ler_lineage, orq.store, spec_id.upper(), agora()))
        except NaoEncontrado as exc:
            raise Recusa(f"A spec {spec_id} não existe.") from exc

    @mcp.tool()
    def admin_falar_com_persona(persona: str, texto: str, ctx: Context, urgente: bool = False) -> str:
        """Manda uma mensagem sua para uma persona (como no chat da UI). Urgente interrompe o turno atual.
        Para trabalho novo, prefira registrar_demanda: ela chega ao Supervisor e vira spec."""
        autorizar(ctx)
        uuid_p = persona_por_ref(persona)
        orq.mailbox.entregar(
            Mensagem(str(uuid.uuid4()), "usuario", uuid_p, TipoMensagem.MENSAGEM, texto, agora(), urgente=urgente)
        )
        return f"Mensagem entregue a {orq.store.obter_persona(uuid_p).nome}."

    @mcp.tool()
    def admin_pausar(ctx: Context) -> str:
        """Pausa a fábrica: nenhuma persona é acordada até retomar."""
        autorizar(ctx)
        orq.pausar()
        return "Fábrica pausada."

    @mcp.tool()
    def admin_retomar(ctx: Context) -> str:
        """Retoma a fábrica."""
        autorizar(ctx)
        orq.retomar()
        return "Fábrica retomada."

    # ---------- cérebro ----------
    cerebro = orq.ferramentas.cerebro

    @mcp.tool()
    def admin_cerebro_buscar(pergunta: str, ctx: Context, tipo: str | None = None, regiao: str | None = None) -> str:
        """Busca no cérebro da fábrica (negócio, arquitetura, padrões, código, histórico, KBs e docs do repo)."""
        autorizar(ctx)
        return cerebro.buscar(pergunta, tipo, regiao)

    @mcp.tool()
    def admin_cerebro_ler(no: str, ctx: Context) -> str:
        """Um nó do cérebro inteiro, com as relações de saída e de entrada."""
        autorizar(ctx)
        return cerebro.ler(no)

    @mcp.tool()
    def admin_cerebro_contexto(tema: str, ctx: Context) -> str:
        """Pacote sobre um tema: os nós mais relevantes e seus vizinhos."""
        autorizar(ctx)
        return cerebro.montar_contexto(tema)

    @mcp.tool()
    def admin_cerebro_lacunas(ctx: Context) -> str:
        """Erros e lacunas do cérebro: o que a curadoria precisa resolver."""
        autorizar(ctx)
        return cerebro.lacunas()

    @mcp.tool()
    def admin_cerebro_registrar(
        tipo: str,
        titulo: str,
        descricao: str,
        ctx: Context,
        corpo: str = "",
        relacoes: list[str] | None = None,
        fontes: list[str] | None = None,
        no: str | None = None,
    ) -> str:
        """O dono registra ou corrige uma nota do cérebro (regra de negócio, decisão...). Fonte padrão: dono."""
        autorizar(ctx)
        return cerebro.registrar(
            "dono", tipo, titulo, descricao, corpo, relacoes or [], fontes or ["dono"], (), "verificada", no
        )

    return mcp
