from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer

from dark_factory.admin.fabricas import caminho_token_admin, criar_fabrica, resolver_fabrica, token_admin
from dark_factory.admin.service import AdminService, GestaoInvalida
from dark_factory.catalog.agents import AgenteNaoEncontrado, Catalogo
from dark_factory.cli_cerebro import cerebro_app
from dark_factory.domain.models import CatalogoAgentes, Provedor
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.base import VARIAVEL_PERSONA
from dark_factory.providers.isolamento import (
    IsolamentoIndisponivel,
    Nivel,
    exigir,
    nivel_efetivo,
    verificar_sandbox_disponivel,
)
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora

app = typer.Typer(
    help="dark_factory: fábrica de personas de agentes de IA com hierarquia, worktrees e git.", no_args_is_help=True
)
fabrica_app = typer.Typer(help="Criar e listar fábricas.", no_args_is_help=True)
persona_app = typer.Typer(help="Gerenciar personas.", no_args_is_help=True)
agente_app = typer.Typer(help="Ver e editar agentes-base.", no_args_is_help=True)
app.add_typer(fabrica_app, name="factory")
app.add_typer(persona_app, name="persona")
app.add_typer(agente_app, name="agente")
app.add_typer(cerebro_app, name="cerebro")

OpcFabrica = Annotated[str | None, typer.Option("--fabrica", "-f", help="Nome registrado ou pasta da fábrica.")]


def _fabrica(ref: str | None) -> FactoryStore:
    try:
        return resolver_fabrica(ref)
    except LookupError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


def _persona_uuid(store: FactoryStore, ref: str) -> str:
    for p in store.listar_personas():
        if ref.lower() in (p.uuid.lower(), p.nome.lower()):
            return p.uuid
    typer.secho(f"persona '{ref}' não existe", fg="red", err=True)
    raise typer.Exit(1)


def _url_base(porta: int | None) -> str:
    return f"http://127.0.0.1:{porta or registry.carregar().porta_ui}"


# ---------------------------------------------------------------- guarda das personas
PROIBIDOS_EM_SESSAO = {"serve", "init", "stop", "new"}


def _recusar_dentro_de_persona(ctx: typer.Context) -> None:
    """Uma persona não sobe, cria nem derruba fábricas: só o dono faz isso."""
    if os.environ.get(VARIAVEL_PERSONA) and ctx.invoked_subcommand in PROIBIDOS_EM_SESSAO:
        typer.echo(
            f"{ctx.command_path} {ctx.invoked_subcommand} não pode rodar dentro da sessão de uma persona.", err=True
        )
        raise typer.Exit(2)


@app.callback()
def principal(ctx: typer.Context) -> None:
    """dark_factory: fábrica local de agentes de IA."""
    _recusar_dentro_de_persona(ctx)


@fabrica_app.callback()
def fabricas(ctx: typer.Context) -> None:
    """Criar e listar fábricas."""
    _recusar_dentro_de_persona(ctx)


# ---------------------------------------------------------------- instalação
@app.command()
def init() -> None:
    """Prepara DARK_FACTORY_HOME (registro de fábricas e token do MCP de administração)."""
    home = registry.home()
    home.mkdir(parents=True, exist_ok=True)
    if not (home / "FACTORIES.md").exists():
        registry.salvar(registry.Registro())
    token_admin()
    typer.echo(f"Pronto: {home}\nPróximo passo: dark-factory factory new <pasta> --nome <nome> --repo <url-ou-caminho>")


@fabrica_app.command("new")
def fabrica_nova(
    pasta: Path,
    nome: Annotated[str, typer.Option(help="Nome da fábrica.")],
    repo: Annotated[str, typer.Option(help="URL ou caminho do repositório alvo.")],
    branch: Annotated[str, typer.Option(help="Branch base do alvo.")] = "main",
    catalogo: Annotated[
        list[str] | None, typer.Option(help="provedor:pasta de agentes, ex.: claude:~/.claude/agents")
    ] = None,
    teto: Annotated[float | None, typer.Option(help="Teto de gasto em US$ (pausa ao atingir).")] = None,
    gate: Annotated[
        str | None,
        typer.Option(help='Comando que precisa passar antes de integrar e mergear, ex.: "uv run pytest -q".'),
    ] = None,
    modelo: Annotated[
        str | None,
        typer.Option(help="Modelo de equipe: feature, bugfix ou refatoracao (dark-factory factory modelos)."),
    ] = None,
) -> None:
    """Cria uma fábrica: pasta com git próprio, clone do alvo, Supervisor e Revisor de PR."""
    catalogos = []
    for item in catalogo or []:
        provedor, _, caminho = item.partition(":")
        catalogos.append(CatalogoAgentes(Provedor(provedor), caminho))
    try:
        store = asyncio.run(criar_fabrica(pasta, nome, repo, branch, tuple(catalogos), teto, gate, modelo))
    except (FileExistsError, OSError, RuntimeError, ValueError, GestaoInvalida) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Fábrica '{nome}' criada em {store.raiz}\nInicie com: dark-factory serve --fabrica {store.raiz}")


@app.command()
def quickstart(
    repo: Annotated[str | None, typer.Option(help="URL ou caminho do repositório alvo.")] = None,
    nome: Annotated[str | None, typer.Option(help="Nome da fábrica.")] = None,
    pasta: Annotated[Path | None, typer.Option(help="Onde criar a fábrica.")] = None,
    modelo: Annotated[str | None, typer.Option(help="Modelo de equipe: feature, bugfix ou refatoracao.")] = None,
    gate: Annotated[str | None, typer.Option(help="Comando de testes que precisa passar.")] = None,
    teto: Annotated[float | None, typer.Option(help="Teto de gasto em US$.")] = None,
    isolamento: Annotated[str | None, typer.Option(help="nenhum, regras ou sandbox.")] = None,
    conectar_a: Annotated[
        str | None, typer.Option("--conectar", help="claude, cursor ou nenhum: onde instalar skills e o MCP.")
    ] = None,
    demanda_exemplo: Annotated[
        bool | None, typer.Option("--demanda-exemplo/--sem-demanda-exemplo", help="Registra uma demanda de exemplo.")
    ] = None,
    sim: Annotated[bool, typer.Option("--sim", help="Aceita o padrão de tudo o que não veio por opção.")] = False,
    detectar: Annotated[bool, typer.Option("--detectar", help="Só mostra o que foi detectado; não cria nada.")] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Com --detectar, a saída em JSON.")] = False,
) -> None:
    """Primeira execução guiada: pergunta o mínimo, detecta o gate e cria a fábrica pronta para demandas."""
    from dark_factory.admin import quickstart as qs

    if detectar:
        dados = qs.detectar(repo)
        if como_json:
            typer.echo(json.dumps(dados, ensure_ascii=False, indent=2))
        else:
            for chave, valor in dados.items():
                typer.echo(f"{chave}: {valor}")
        return

    def escolher(dado: Any, pergunta: str, padrao: Any, **kw: Any) -> Any:
        if dado is not None:
            return dado
        if sim:
            return padrao
        return typer.prompt(pergunta, default=padrao, **kw)

    padrao_repo = str(Path.cwd()) if (Path.cwd() / ".git").exists() else None
    repo = escolher(repo, "Repositório alvo (URL ou caminho)", padrao_repo)
    if not repo:
        typer.secho("Informe o repositório alvo com --repo.", fg="red", err=True)
        raise typer.Exit(1)
    detectado = qs.detectar(repo)
    gates = detectado["gates"]
    if gates and gate is None and not sim:
        typer.echo(f"Comandos de teste detectados: {', '.join(gates)}")
    nome = escolher(nome, "Nome da fábrica", qs.nome_do_repo(repo))
    plano = qs.Plano(
        repo=repo,
        nome=nome,
        pasta=Path(escolher(pasta, "Pasta da fábrica", str(qs.pasta_padrao(nome)))).expanduser(),
        modelo=escolher(
            modelo,
            "Modelo de equipe (feature, bugfix, refatoracao)",
            qs.MODELO_PADRAO,
        ),
        gate=escolher(gate, "Comando de testes (vazio: sem gate)", gates[0] if gates else "") or None,
        teto=escolher(teto, "Teto de gasto em US$", qs.TETO_PADRAO, type=float) or None,
        isolamento=escolher(isolamento, "Isolamento (nenhum, regras, sandbox)", "regras"),
        conectar=escolher(
            conectar_a, "Conectar a qual ferramenta (claude, cursor, nenhum)", detectado["padroes"]["conectar"]
        ),
        demanda_exemplo=bool(escolher(demanda_exemplo, "Registrar uma demanda de exemplo?", True, type=bool)),
    )
    if plano.conectar not in ("claude", "cursor", "nenhum"):
        typer.secho("--conectar aceita claude, cursor ou nenhum.", fg="red", err=True)
        raise typer.Exit(1)
    typer.echo(
        f"\nCriando '{plano.nome}' em {plano.pasta}\n  alvo: {plano.repo}\n  equipe: {plano.modelo}"
        f"\n  gate: {plano.gate or 'detectar no clone'}\n  teto: "
        f"{'sem teto' if plano.teto is None else f'US$ {plano.teto:g}'}\n  isolamento: {plano.isolamento}"
    )
    try:
        store = asyncio.run(qs.executar(plano))
    except (FileExistsError, OSError, RuntimeError, ValueError, GestaoInvalida) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    f = store.carregar_fabrica()
    typer.echo(f"✓ fábrica criada; gate: {f.gates.comando if f.gates else 'nenhum (configure gates no FACTORY.md)'}")
    if plano.conectar != "nenhum":
        conectar(plano.conectar, projeto=None, porta=None, sem_mcp=False)
    with contextlib.suppress(typer.Exit):
        doctor(fabrica=str(store.raiz))
    if plano.demanda_exemplo:
        typer.echo("✓ demanda de exemplo registrada; o Supervisor a recebe quando a fábrica subir")
    typer.echo(f"\nSuba a fábrica com: dark-factory serve -f {store.raiz}")


@fabrica_app.command("modelos")
def fabrica_modelos() -> None:
    """Modelos de equipe prontos para --modelo."""
    from dark_factory.admin.modelos import listar_modelos

    for m in listar_modelos():
        equipe = ", ".join(f"{p['nome']} ({p['funcao']})" for p in m.personas)
        typer.echo(f"{m.nome}: {m.descricao}\n  {equipe}")


@fabrica_app.command("list")
def fabrica_listar() -> None:
    """Fábricas registradas nesta máquina."""
    for raiz in registry.carregar().fabricas:
        if (raiz / "FACTORY.md").exists():
            f = FactoryStore(raiz).carregar_fabrica()
            typer.echo(f"{f.nome}\t{raiz}\t{f.repo_alvo}")


@app.command()
def serve(fabrica: OpcFabrica = None, porta: Annotated[int | None, typer.Option(help="Porta local.")] = None) -> None:
    """Sobe a fábrica: orquestrador, UI, API, MCP da fábrica e MCP de administração em 127.0.0.1."""
    import uvicorn

    from dark_factory.admin.mcp_admin import criar_mcp_admin
    from dark_factory.api.app import com_mcp
    from dark_factory.host_svc import escolher_host
    from dark_factory.mcp_server.server import criar_servidor_mcp
    from dark_factory.orchestrator.processos import RegistroServe, encerrar_sessoes_orfas
    from dark_factory.orchestrator.runtime import Orquestrador
    from dark_factory.orchestrator.spec_flow import FluxoDeSpec
    from dark_factory.providers import criar_adaptador

    store = _fabrica(fabrica)
    porta = porta or registry.carregar().porta_ui
    registro = RegistroServe(store.runtime)
    if (ativo := registro.ativo()) is not None:
        typer.echo(
            f"Esta fábrica já está no ar (pid {ativo.pid}, porta {ativo.porta}). Use dark-factory stop.", err=True
        )
        raise typer.Exit(1)
    if orfas := encerrar_sessoes_orfas(store.runtime):
        typer.echo(f"Encerradas {len(orfas)} sessões que sobraram de um serve anterior.")
    nivel = Nivel(store.carregar_fabrica_commitada().isolamento)
    try:
        exigir(nivel)
    except IsolamentoIndisponivel as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    if rebaixadas := [
        f"{p.nome} ({p.provedor.value})"
        for p in store.listar_personas()
        if p.ativo and nivel_efetivo(nivel, p.provedor.value) is not nivel
    ]:
        typer.secho(
            f"Atenção: {', '.join(rebaixadas)} rodam no nível 'regras', não em '{nivel.value}': o provedor não tem "
            "sandbox próprio, e um comando de shell permitido ainda lê fora da pasta. Veja docs/ISOLATION.md.",
            fg="yellow",
            err=True,
        )
    if (store.raiz / "repo" / "HEAD").exists() and (movidos := asyncio.run(Worktrees(store.raiz).migrar_layout())):
        typer.echo(f"{movidos} worktree(s) movidos para o layout por persona (worktrees/<persona>/<spec>).")
    orq = Orquestrador.montar(
        store,
        f"http://127.0.0.1:{porta}/mcp",
        lambda p: criar_adaptador(p.provedor),
        lambda o: FluxoDeSpec(
            o.store, o.worktrees, escolher_host(o.store.carregar_fabrica()), o.mailbox, o.eventos, o.integracao
        ),
    )
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    typer.echo(f"dark_factory · {store.carregar_fabrica().nome} → http://127.0.0.1:{porta}")
    # sessões vivas mantêm conexões abertas com o MCP; sem prazo, o desligamento esperaria por elas para sempre
    registro.registrar(porta)
    try:
        uvicorn.run(asgi, host="127.0.0.1", port=porta, log_level="warning", timeout_graceful_shutdown=5)
    finally:
        registro.remover()
        encerrar_sessoes_orfas(store.runtime)


@app.command()
def status(
    fabrica: OpcFabrica = None,
    todas: Annotated[bool, typer.Option("--todas", help="Inclui specs já mergeadas.")] = False,
    spec: Annotated[str | None, typer.Option(help="Mostra as tarefas de uma spec (ex.: SPEC-003).")] = None,
    linha: Annotated[bool, typer.Option("--linha", help="Com --spec, mostra também a linha do tempo.")] = False,
    fabricas: Annotated[
        bool, typer.Option("--fabricas", help="Uma linha por fábrica desta máquina, com o total somado.")
    ] = False,
) -> None:
    """Panorama da fábrica: situação, equipe, specs em aberto e demandas. Funciona com a fábrica fora do ar.
    Sem -f e com várias fábricas registradas, mostra a tabela do conjunto (como --fabricas)."""
    from dark_factory.admin.painel import resumo_do_conjunto, tabela
    from dark_factory.admin.panorama import AoVivo, detalhe_spec, linha_do_tempo, panorama
    from dark_factory.admin.roteamento import registradas
    from dark_factory.orchestrator.processos import RegistroServe

    if fabricas or (fabrica is None and not spec and len(registradas()) > 1):
        typer.echo(tabela(resumo_do_conjunto()))
        return
    store = _fabrica(fabrica)
    if spec:
        try:
            typer.echo(detalhe_spec(store, spec.upper()))
            if linha:
                typer.echo("\n" + linha_do_tempo(store, spec.upper()))
        except NaoEncontrado:
            typer.secho(f"A spec {spec} não existe.", fg="red", err=True)
            raise typer.Exit(1) from None
        return
    ao_vivo = None
    if (ativo := RegistroServe(store.runtime).ativo()) is not None:
        try:
            r = httpx.get(f"http://127.0.0.1:{ativo.porta}/api/fabrica", timeout=5).json()
            personas = httpx.get(f"http://127.0.0.1:{ativo.porta}/api/personas", timeout=5).json()
            ao_vivo = AoVivo(
                r["pausada"], r["motivo"], r["custo_total_usd"], {p["uuid"]: p["estado"] for p in personas}
            )
        except (httpx.HTTPError, KeyError, ValueError):
            ao_vivo = None
    typer.echo(panorama(store, ao_vivo, todas))


@app.command()
def metricas(
    fabrica: OpcFabrica = None,
    desde: Annotated[str | None, typer.Option(help="Janela: 7d, 24h ou 30m. Sem ela, desde o começo.")] = None,
) -> None:
    """Métricas por persona, modelo e provedor: concluídas, devoluções, aprovações, custo e tempo por tarefa.
    Lê os arquivos da fábrica; funciona com ela fora do ar."""
    from dark_factory.telemetry.metricas import Metricas, intervalo, relatorio

    store = _fabrica(fabrica)
    try:
        corte = intervalo(desde)
    except ValueError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(2) from None
    typer.echo(relatorio(Metricas(store.runtime, store.listar_personas()).calcular(corte)))


@app.command("relatorio")
def relatorio_de_entregas(
    fabrica: OpcFabrica = None,
    periodo: Annotated[str | None, typer.Option(help="7d, 30d, 90d ou uma data (AAAA-MM-DD). Sem ele, tudo.")] = "30d",
    ate: Annotated[str | None, typer.Option(help="Fim do período (AAAA-MM-DD). Sem ele, agora.")] = None,
    como_json: Annotated[bool, typer.Option("--json", help="Sai em JSON (a forma da API).")] = False,
    como_csv: Annotated[bool, typer.Option("--csv", help="Sai em CSV: uma linha por spec entregue.")] = False,
) -> None:
    """Relatório de entregas do período, em Markdown: specs entregues (pela data do merge), PRs, aprovação na 1ª
    revisão, mediana demanda → merge, custo, onde o tempo das specs vai e a tabela das specs. Lê os arquivos da
    fábrica; funciona com ela fora do ar. Para tudo, use --periodo tudo."""
    from dark_factory.admin.relatorio import csv_do_relatorio, ler_relatorio, markdown_do_relatorio, periodo_de

    store = _fabrica(fabrica)
    try:
        janela = periodo_de(None if periodo in (None, "", "tudo") else periodo, ate, agora())
    except ValueError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(2) from None
    dados = ler_relatorio(store, janela, agora())
    if como_json:
        typer.echo(json.dumps(dados, ensure_ascii=False, indent=2))
    elif como_csv:
        typer.echo(csv_do_relatorio(dados), nl=False)
    else:
        typer.echo(markdown_do_relatorio(dados, store.carregar_fabrica().nome), nl=False)


@app.command()
def quadro(
    fabrica: OpcFabrica = None,
    so_andamento: Annotated[bool, typer.Option("--so-andamento", help="Só a coluna Em andamento.")] = False,
    como_json: Annotated[bool, typer.Option("--json", help="Sai em JSON (a mesma forma de GET /api/quadro).")] = False,
) -> None:
    """Quadro de tarefas das specs abertas: A fazer, Em andamento, Bloqueada e Feita, com tempo na coluna e o que
    está parado. Com o serve no ar, mostra também os gates rodando; fora do ar, lê os arquivos."""
    from dark_factory.admin.quadro import ler_quadro, texto_do_quadro
    from dark_factory.orchestrator.processos import RegistroServe

    store = _fabrica(fabrica)
    dados: dict[str, Any] | None = None
    if (ativo := RegistroServe(store.runtime).ativo()) is not None:
        try:
            resposta = httpx.get(f"http://127.0.0.1:{ativo.porta}/api/quadro", timeout=5)
            resposta.raise_for_status()  # um serve antigo, sem /api/quadro, cai na leitura dos arquivos
            dados = resposta.json()
        except (httpx.HTTPError, ValueError):
            dados = None
    if dados is None:
        dados = ler_quadro(store, {}, agora()).como_dict()
    typer.echo(json.dumps(dados, ensure_ascii=False, indent=2) if como_json else texto_do_quadro(dados, so_andamento))


@app.command()
def aprovar(
    spec: Annotated[str, typer.Argument(help="Spec aguardando o dono, ex.: SPEC-003.")],
    fabrica: OpcFabrica = None,
    reprovar: Annotated[
        list[str] | None, typer.Option("--reprovar", help="Reprova com este motivo (repita para vários).")
    ] = None,
) -> None:
    """Modo de aprovação 'dono': aprova o merge da spec ou reprova com motivos. Precisa da fábrica no ar."""
    from dark_factory.orchestrator.processos import RegistroServe

    store = _fabrica(fabrica)
    if (ativo := RegistroServe(store.runtime).ativo()) is None:
        typer.secho("A fábrica precisa estar no ar (dark-factory serve).", fg="red", err=True)
        raise typer.Exit(1)
    corpo = {"aprovar": not reprovar, "motivos": reprovar or []}
    r = httpx.post(f"http://127.0.0.1:{ativo.porta}/api/specs/{spec}/aprovacao", json=corpo, timeout=120)
    if r.status_code != 200:
        typer.secho(r.json().get("detail", r.text), fg="red", err=True)
        raise typer.Exit(1)
    dados = r.json()
    extra = f" · tarefas de correção: {', '.join(dados['tarefas'])}" if dados["tarefas"] else ""
    typer.echo(f"{spec.upper()}: {dados['status']}{extra}")


spec_app = typer.Typer(help="Operar specs.", no_args_is_help=True)
app.add_typer(spec_app, name="spec")


@spec_app.command("liberar")
def spec_liberar(
    spec: Annotated[str, typer.Argument(help="Spec bloqueada pelo teto de gasto, ex.: SPEC-003.")],
    mais: Annotated[float, typer.Option("--mais", help="Quanto somar ao teto da spec, em US$.")],
    fabrica: OpcFabrica = None,
) -> None:
    """Soma ao teto de gasto da spec; abaixo do novo teto, ela volta a andar. Com a fábrica no ar, vai pela API."""
    from dark_factory.orchestrator.events import EventBus
    from dark_factory.orchestrator.mailbox import Mailbox
    from dark_factory.orchestrator.orcamento import Orcamento, OrcamentoInvalido
    from dark_factory.orchestrator.processos import RegistroServe
    from dark_factory.telemetry.index import Telemetria

    store = _fabrica(fabrica)
    spec = spec.upper()
    if (ativo := RegistroServe(store.runtime).ativo()) is not None:
        r = httpx.post(f"http://127.0.0.1:{ativo.porta}/api/specs/{spec}/liberar", json={"mais_usd": mais}, timeout=30)
        if r.status_code != 200:
            typer.secho(r.json().get("detail", r.text), fg="red", err=True)
            raise typer.Exit(1)
        teto, bloqueada = r.json()["teto_usd"], r.json()["bloqueada_orcamento"]
    else:
        orcamento = Orcamento(store, Telemetria.carregar(store.runtime), Mailbox(store.runtime), EventBus())
        try:
            teto = orcamento.liberar(spec, mais)
        except (OrcamentoInvalido, NaoEncontrado) as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from None
        bloqueada = store.obter_spec(spec).bloqueada_orcamento
    situacao = "continua bloqueada (o gasto ainda passa do teto)" if bloqueada else "liberada"
    typer.echo(f"{spec}: teto agora US$ {teto:.2f}; {situacao}.")


@spec_app.command("lineage")
def spec_lineage(
    spec: Annotated[str, typer.Argument(help="Id da spec, ex.: SPEC-012.")],
    fabrica: OpcFabrica = None,
    como_json: Annotated[
        bool, typer.Option("--json", help="Sai em JSON (a mesma forma de GET /api/specs/X/lineage).")
    ] = False,
) -> None:
    """Tudo o que aconteceu na spec: números, etapas, tarefas e commits (os vigentes e os substituídos, com o
    motivo). Lê os arquivos da fábrica; funciona com ela fora do ar e depois do merge."""
    from dark_factory.admin.lineage import ler_lineage, texto_do_lineage

    store = _fabrica(fabrica)
    try:
        dados = ler_lineage(store, spec.upper(), agora())
    except NaoEncontrado:
        typer.secho(f"A spec {spec} não existe.", fg="red", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(dados, ensure_ascii=False, indent=2) if como_json else texto_do_lineage(dados))


@app.command()
def painel(porta: Annotated[int, typer.Option(help="Porta local do painel.")] = 7799) -> None:
    """Painel só de leitura com todas as fábricas desta máquina: situação, specs, o que espera o dono e o gasto."""
    import uvicorn

    from dark_factory.admin.painel import criar_app_painel

    typer.echo(f"Painel em http://127.0.0.1:{porta} (Ctrl+C para sair)")
    uvicorn.run(criar_app_painel(), host="127.0.0.1", port=porta, log_level="warning")


@app.command("notificar-teste")
def notificar_teste(fabrica: OpcFabrica = None) -> None:
    """Manda um aviso de exemplo a cada destino de notificações da fábrica e diz o que aconteceu com cada um."""
    from dark_factory.notify.notificador import Aviso, enviar

    store = _fabrica(fabrica)
    f = store.carregar_fabrica()
    if not f.notificacoes:
        typer.echo("Nenhum destino em notificacoes no FACTORY.md.")
        raise typer.Exit(1)
    aviso = Aviso("teste", f"[{f.nome}] Teste de notificação", "Se você está lendo isto, o destino funciona.")
    falhou = False
    for destino in f.notificacoes:
        motivo = asyncio.run(enviar(destino, aviso))
        falhou = falhou or motivo is not None
        typer.echo(
            f"{'✓' if motivo is None else '✗'} {destino.tipo} ({destino.url_env}){': ' + motivo if motivo else ''}"
        )
    raise typer.Exit(1 if falhou else 0)


@app.command()
def stop(fabrica: OpcFabrica = None) -> None:
    """Para o serve desta fábrica (SIGTERM, com SIGKILL após 15 s) e encerra sessões que tenham sobrado."""
    from dark_factory.orchestrator.processos import RegistroServe, encerrar_sessoes_orfas

    store = _fabrica(fabrica)
    parou = RegistroServe(store.runtime).parar()
    orfas = encerrar_sessoes_orfas(store.runtime)
    if not parou and not orfas:
        typer.echo("A fábrica não está no ar.")
        return
    typer.echo("Fábrica parada." + (f" {len(orfas)} sessões órfãs encerradas." if orfas else ""))


PROVEDOR_DO_CLI = {"claude": "claude", "cursor (agent)": "cursor", "opencode": "opencode"}
VERSOES_DO_CODIGO = {"claude": "2.1", "cursor": "2026.12", "opencode": "1.17"}
"""Versões com que os adaptadores foram escritos; valem enquanto `verificar-provedores` não rodou na máquina."""


def _maior_menor(texto: str) -> str | None:
    achada = re.search(r"\d+\.\d+", texto)
    return achada.group(0) if achada else None


def aviso_de_versao(nome: str, saida: str) -> str | None:
    """O formato do stream dos CLIs muda entre versões; avisa quando a instalada difere da validada (a gravada
    por `verificar-provedores` nesta máquina ou, sem ela, a do código)."""
    from dark_factory.providers.contrato import ler_validadas

    provedor = PROVEDOR_DO_CLI.get(nome)
    achada = _maior_menor(saida)
    if provedor is None or achada is None:
        return None
    verificada = ler_validadas().get(provedor, {}).get("versao")
    referencia = _maior_menor(verificada) if verificada else VERSOES_DO_CODIGO[provedor]
    if achada == referencia:
        return None
    origem = "nesta máquina" if verificada else "no código"
    return (
        f"! {nome}: validado com {referencia}.x ({origem}); com {achada} o formato do stream pode ter mudado. "
        "Rode dark-factory verificar-provedores"
    )


@app.command("verificar-provedores")
def verificar_provedores(
    provedor: Annotated[
        str | None, typer.Option(help="claude, cursor ou opencode; sem ele, todos os instalados.")
    ] = None,
) -> None:
    """Roda um turno real mínimo em cada CLI de provedor instalado, retoma a sessão e confere o stream e o custo.
    Gasta alguns centavos por provedor. A versão que passa fica gravada e é a que o doctor passa a comparar."""
    import tempfile

    from dark_factory.providers.contrato import BINARIO_PADRAO, gravar_validada, verificar

    alvos = [Provedor(provedor)] if provedor else list(Provedor)
    falhou = False
    for p in alvos:
        if not shutil.which(BINARIO_PADRAO[p]):
            typer.echo(f"· {p.value}: {BINARIO_PADRAO[p]} não instalado, pulado")
            continue
        with tempfile.TemporaryDirectory(prefix="df-verificacao-") as pasta:
            v = asyncio.run(verificar(p, Path(pasta)))
        if v.ok:
            gravar_validada(v)
            custo = f"US$ {v.custo_usd:.4f}" if v.custo_usd else "custo não informado pelo CLI"
            typer.echo(f"✓ {p.value} {v.versao}: stream e retomada ok, {custo}")
            continue
        falhou = True
        typer.echo(f"✗ {p.value} {v.versao}:")
        for problema in v.problemas:
            typer.echo(f"  - {problema}")
    raise typer.Exit(1 if falhou else 0)


@app.command()
def doctor(fabrica: OpcFabrica = None) -> None:
    """Confere dependências (git, claude, cursor, gh, az) e a saúde das fábricas."""
    ok = True
    for nome, args, obrigatorio in (
        ("git", ["git", "--version"], True),
        ("claude", ["claude", "--version"], True),
        ("cursor (agent)", ["agent", "--version"], False),
        ("opencode", ["opencode", "--version"], False),
        ("gh", ["gh", "--version"], False),
        ("az", ["az", "version", "--output", "tsv"], False),
    ):
        binario = shutil.which(args[0])
        if not binario:
            typer.echo(f"{'✗' if obrigatorio else '·'} {nome}: não encontrado{'' if obrigatorio else ' (opcional)'}")
            ok = ok and not obrigatorio
            continue
        try:
            saida = subprocess.run(args, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
        except (OSError, subprocess.SubprocessError):
            typer.echo(f"{'✗' if obrigatorio else '·'} {nome}: {binario} não respondeu a {' '.join(args[1:])}")
            ok = ok and not obrigatorio
            continue
        typer.echo(f"✓ {nome}: {saida[0] if saida else binario}")
        aviso = aviso_de_versao(nome, saida[0] if saida else "")
        if aviso:
            typer.echo(aviso)
    typer.echo(f"{'✓' if caminho_token_admin().exists() else '✗'} token de administração ({caminho_token_admin()})")
    sandbox = verificar_sandbox_disponivel()
    typer.echo(f"{'✓' if sandbox is None else '·'} sandbox do sistema: {sandbox or 'disponível'}")
    lojas = [_fabrica(fabrica)] if fabrica else [FactoryStore(p) for p in registry.carregar().fabricas]
    for store in lojas:
        if not (store.raiz / "FACTORY.md").exists():
            typer.echo(f"✗ fábrica registrada sumiu: {store.raiz}")
            ok = False
            continue
        f = store.carregar_fabrica()
        problemas = [
            m
            for m, falhou in (
                ("sem clone do alvo (repo/)", not (store.raiz / "repo" / "HEAD").exists()),
                ("sem Supervisor", not f.supervisor),
                ("sem Revisor de PR", not f.revisor_pr),
            )
            if falhou
        ]
        typer.echo(f"{'✓' if not problemas else '✗'} {f.nome}: {', '.join(problemas) or 'ok'}")
        if f.gates is None:
            typer.echo(f"· {f.nome}: sem gate; integrações e merges não são verificados (gates no FACTORY.md)")
        nivel = Nivel(f.isolamento)
        typer.echo(f"{'✓' if nivel is not Nivel.NENHUM else '!'} {f.nome}: isolamento {nivel.value}")
        if nivel is Nivel.SANDBOX and sandbox:
            typer.echo(f"✗ {f.nome}: isolamento 'sandbox' sem sandbox do sistema; a fábrica não sobe ({sandbox})")
            problemas.append("sandbox indisponível")
        for p in store.listar_personas():
            efetivo = nivel_efetivo(nivel, p.provedor.value)
            if p.ativo and efetivo is not nivel:
                typer.echo(
                    f"· {f.nome}: {p.nome} ({p.provedor.value}) fica em '{efetivo.value}' (ver docs/ISOLATION.md)"
                )
        if store.fabrica_alterada_fora():
            typer.echo(f"! {f.nome}: FACTORY.md tem mudança não commitada; a fábrica usa a versão commitada")
        ok = ok and not problemas
    raise typer.Exit(0 if ok else 1)


# ---------------------------------------------------------------- demandas
@app.command()
def demanda(
    pedido: Annotated[str, typer.Argument(help="O pedido em texto livre; a primeira linha vira o título.")],
    texto: Annotated[str, typer.Option(help="Descrição, se o pedido for só o título.")] = "",
    arquivo: Annotated[Path | None, typer.Option(help="Ler a descrição de um arquivo.")] = None,
    prioridade: Annotated[str, typer.Option(help="baixa, normal ou alta.")] = "normal",
    fabrica: OpcFabrica = None,
    novo_projeto: Annotated[
        str | None, typer.Option("--novo-projeto", help="Cria o repositório e a fábrica com este nome antes.")
    ] = None,
    host: Annotated[str, typer.Option(help="Com --novo-projeto: local, github ou azure.")] = "local",
    azure: Annotated[str | None, typer.Option(help="Com --host azure: org/projeto.")] = None,
    pasta_projeto: Annotated[
        Path | None, typer.Option("--pasta-projeto", help="Onde criar o repositório (padrão: ~/projetos/<nome>).")
    ] = None,
    modelo: Annotated[str, typer.Option(help="Com --novo-projeto: modelo de equipe da fábrica.")] = "feature",
) -> None:
    """Registra uma demanda. Sem -f, vai para a fábrica citada no texto, a da pasta atual ou a única; na dúvida,
    pergunta. Uma issue citada (#12, URL do GitHub ou do Azure DevOps) entra na demanda, e o PR a fecha."""
    from dark_factory.admin.roteamento import FabricaAmbigua, resolver_destino
    from dark_factory.host_svc import escolher_host
    from dark_factory.host_svc.base import HostErro, issue_citada

    descricao = arquivo.read_text(encoding="utf-8") if arquivo else texto
    titulo = pedido.strip().splitlines()[0][:100] if pedido.strip() else "Demanda"
    corpo = descricao or pedido
    if novo_projeto:
        store = _criar_projeto(novo_projeto, host, azure, pasta_projeto, modelo)
    else:
        try:
            store = resolver_destino(f"{pedido}\n{descricao}", fabrica, Path.cwd())
        except FabricaAmbigua as exc:
            store = _perguntar_fabrica(exc.candidatas)
        except LookupError as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from exc
    numero = issue_citada(f"{pedido}\n{descricao}")
    if numero:
        try:
            issue = asyncio.run(escolher_host(store.carregar_fabrica()).ler_issue(numero))
        except HostErro as exc:
            typer.secho(f"Não li a issue {numero} ({exc}); a demanda segue sem vínculo.", fg="yellow", err=True)
            numero = None
        else:
            if issue_citada(titulo) and len(titulo.split()) <= 2:  # o pedido era só a referência
                titulo = issue.titulo[:100] or titulo
            corpo = f"{corpo}\n\nIssue {numero}: {issue.url}\n\n{issue.titulo}\n\n{issue.corpo}".strip()
    nome = store.carregar_fabrica().nome
    d = AdminService(store).registrar_demanda(titulo, corpo, origem="cli", prioridade=prioridade, issue=numero)
    vinculo = f" (issue {numero} vinculada: o PR vai fechá-la)" if numero else ""
    typer.echo(f"Demanda registrada na fábrica {nome}{vinculo}: {d.arquivo}")


def _perguntar_fabrica(candidatas: list[FactoryStore]) -> FactoryStore:
    if not candidatas:
        typer.secho(
            "Nenhuma fábrica registrada. Crie uma com dark-factory quickstart, ou use --novo-projeto.",
            fg="red",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo("Mais de uma fábrica pode receber a demanda:")
    for i, s in enumerate(candidatas, 1):
        f = s.carregar_fabrica()
        typer.echo(f"  {i}. {f.nome} ({f.repo_alvo})")
    try:
        escolha: int = typer.prompt("Qual delas", type=int)
    except typer.Abort:  # sem terminal (ex.: chamado por um assistente): quem chamou pergunta e repete com -f
        typer.secho("Repita com -f <nome da fábrica>.", fg="yellow", err=True)
        raise typer.Exit(2) from None
    if not 1 <= escolha <= len(candidatas):
        typer.secho("Opção inválida.", fg="red", err=True)
        raise typer.Exit(1)
    return candidatas[escolha - 1]


def _criar_projeto(nome: str, host: str, azure: str | None, pasta: Path | None, modelo: str) -> FactoryStore:
    """Projeto novo: repositório (local, GitHub ou Azure DevOps) e a fábrica dele, com os padrões do quickstart."""
    from dark_factory.admin import quickstart as qs
    from dark_factory.admin.projeto_novo import ProjetoInvalido, criar_repositorio

    destino = (pasta or Path.home() / "projetos" / qs.pasta_padrao(nome).name).expanduser()
    try:
        repo = criar_repositorio(nome, destino, host, azure)
        store = asyncio.run(qs.executar(qs.Plano(repo=repo, nome=nome, pasta=qs.pasta_padrao(nome), modelo=modelo)))
    except (ProjetoInvalido, FileExistsError, OSError, RuntimeError, ValueError, GestaoInvalida) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"✓ repositório {repo}\n✓ fábrica {nome} em {store.raiz}; suba com: dark-factory serve -f {store.raiz}")
    return store


# ---------------------------------------------------------------- personas
@persona_app.command("list")
def persona_listar(fabrica: OpcFabrica = None) -> None:
    """Personas da fábrica."""
    store = _fabrica(fabrica)
    nomes = {p.uuid: p.nome for p in store.listar_personas()}
    for p in store.listar_personas():
        chefe = nomes.get(p.superior or "", "—")
        inativa = "" if p.ativo else "\tINATIVA"
        typer.echo(f"{p.nome}\t{p.funcao}\tchefe: {chefe}\t{p.provedor.value}/{p.modelo}\t{p.agente_base}{inativa}")


@persona_app.command("new")
def persona_criar(
    nome: str,
    funcao: Annotated[str, typer.Option()],
    agente: Annotated[str, typer.Option(help="Agente-base: nome do catálogo ou caminho de um .md.")],
    modelo: Annotated[str, typer.Option()] = "claude-haiku-5-5",
    provedor: Annotated[str, typer.Option(help="claude, cursor ou opencode.")] = "claude",
    chefe: Annotated[str | None, typer.Option(help="Nome ou UUID do chefe.")] = None,
    skill: Annotated[list[str] | None, typer.Option()] = None,
    mcp: Annotated[list[str] | None, typer.Option()] = None,
    contexto: Annotated[int, typer.Option(help="Janela de contexto máxima.")] = 120_000,
    pode_criar: Annotated[bool, typer.Option(help="Pode contratar subordinados.")] = False,
    fabrica: OpcFabrica = None,
) -> None:
    """Contrata uma persona."""
    store = _fabrica(fabrica)
    try:
        p = AdminService(store).criar_persona(
            nome=nome,
            funcao=funcao,
            provedor=provedor,
            modelo=modelo,
            agente_base=agente,
            superior=_persona_uuid(store, chefe) if chefe else None,
            skills=skill or [],
            mcps=mcp or [],
            janela_contexto_max=contexto,
            pode_criar_personas=pode_criar,
        )
    except (GestaoInvalida, AgenteNaoEncontrado, ValueError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{p.nome} criada ({p.uuid})")


@persona_app.command("edit")
def persona_editar(
    persona: str,
    funcao: Annotated[str | None, typer.Option()] = None,
    agente: Annotated[str | None, typer.Option()] = None,
    modelo: Annotated[str | None, typer.Option()] = None,
    provedor: Annotated[str | None, typer.Option()] = None,
    chefe: Annotated[str | None, typer.Option()] = None,
    contexto: Annotated[int | None, typer.Option()] = None,
    pode_criar: Annotated[bool | None, typer.Option()] = None,
    personalidade: Annotated[
        str | None, typer.Option(help="Tom, valores, estilo de trabalho e colaboração (texto livre).")
    ] = None,
    fabrica: OpcFabrica = None,
) -> None:
    """Edita campos de uma persona; a memória é preservada."""
    store = _fabrica(fabrica)
    mudancas = {
        k: v
        for k, v in {
            "funcao": funcao,
            "agente_base": agente,
            "modelo": modelo,
            "provedor": provedor,
            "superior": _persona_uuid(store, chefe) if chefe else None,
            "janela_contexto_max": contexto,
            "pode_criar_personas": pode_criar,
            "personalidade": personalidade,
        }.items()
        if v is not None
    }
    try:
        p = AdminService(store).editar_persona(_persona_uuid(store, persona), **mudancas)
    except (GestaoInvalida, AgenteNaoEncontrado, NaoEncontrado, ValueError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{p.nome} atualizada")


@persona_app.command("disable")
def persona_desativar(persona: str, fabrica: OpcFabrica = None) -> None:
    """Desativa uma persona (arquivos e memória ficam)."""
    store = _fabrica(fabrica)
    p = AdminService(store).editar_persona(_persona_uuid(store, persona), ativo=False)
    typer.echo(f"{p.nome} desativada")


@persona_app.command("retomar")
def persona_retomar(persona: str, fabrica: OpcFabrica = None) -> None:
    """Destrava uma persona travada. Com a fábrica no ar, a sessão é retomada na hora; senão, no próximo serve."""
    from dark_factory.orchestrator.processos import RegistroServe
    from dark_factory.orchestrator.session_state import EstadoSessoes

    store = _fabrica(fabrica)
    uuid_p = _persona_uuid(store, persona)
    ativo = RegistroServe(store.runtime).ativo()
    porta = ativo.porta if ativo else registry.carregar().porta_ui
    url = f"http://127.0.0.1:{porta}/api/personas/{uuid_p}/retomar"
    try:
        r = httpx.post(url, timeout=30)
        r.raise_for_status()
        typer.echo(f"{persona} retomada")
    except httpx.HTTPError:
        EstadoSessoes(store.runtime).atualizar(uuid_p, travada=False, motivo=None, tentativas=0)
        typer.echo(f"{persona} destravada; a fábrica não está no ar, a sessão volta no próximo serve")


# ---------------------------------------------------------------- agentes
@agente_app.command("list")
def agente_listar(fabrica: OpcFabrica = None) -> None:
    """Agentes-base e quem usa cada um."""
    store = _fabrica(fabrica)
    personas = store.listar_personas()
    for a in Catalogo(store.carregar_fabrica()).listar():
        usado = ", ".join(p.nome for p in Catalogo.usado_por(a, personas)) or "—"
        typer.echo(f"{a.nome}\t{a.caminho}\tusado por: {usado}")


@agente_app.command("show")
def agente_ver(agente: str, fabrica: OpcFabrica = None) -> None:
    """Mostra o .md de um agente-base."""
    try:
        a = Catalogo(_fabrica(fabrica).carregar_fabrica()).resolver(agente)
    except AgenteNaoEncontrado as exc:
        typer.secho(f"agente '{agente}' não encontrado", fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"# {a.caminho}\n\n{a.texto}")


@agente_app.command("edit")
def agente_editar(agente: str, fabrica: OpcFabrica = None) -> None:
    """Abre o .md do agente-base no $EDITOR."""
    store = _fabrica(fabrica)
    try:
        a = Catalogo(store.carregar_fabrica()).resolver(agente)
    except AgenteNaoEncontrado as exc:
        typer.secho(f"agente '{agente}' não encontrado", fg="red", err=True)
        raise typer.Exit(1) from exc
    usado = [p.nome for p in Catalogo.usado_por(a, store.listar_personas())]
    if len(usado) > 1:
        typer.secho(f"Atenção: compartilhado por {', '.join(usado)}.", fg="yellow")
    subprocess.run([os.environ.get("EDITOR", "vi"), str(a.caminho)], check=False)


# ---------------------------------------------------------------- chat e administração
@app.command()
def chat(
    persona: Annotated[str | None, typer.Argument(help="Nome ou UUID da persona.")] = None,
    admin: Annotated[bool, typer.Option("--admin", help="Abre o Claude Code com o MCP de administração.")] = False,
    porta: Annotated[int | None, typer.Option()] = None,
    fabrica: OpcFabrica = None,
) -> None:
    """Conversa com uma persona da fábrica em execução, ou (--admin) gerencia a fábrica conversando."""
    base = _url_base(porta)
    if admin:
        config = {"mcpServers": {"dark-factory-admin": {"type": "http", "url": f"{base}/admin/{token_admin()}"}}}
        instrucao = (
            "Você está administrando o dark_factory. Use as ferramentas do MCP dark-factory-admin para listar, criar "
            "e editar fábricas, personas e agentes-base e para registrar demandas. Confirme mudanças com o usuário."
        )
        os.execvp("claude", ["claude", "--mcp-config", json.dumps(config), "--append-system-prompt", instrucao])
    if not persona:
        typer.secho("informe a persona ou use --admin", fg="red", err=True)
        raise typer.Exit(1)
    uuid_p = _persona_uuid(_fabrica(fabrica), persona)
    with httpx.Client(base_url=base, timeout=10) as c:
        vistos = len(c.get(f"/api/personas/{uuid_p}/chat").json())
        typer.echo("Ctrl+C para sair.")
        while True:
            texto = typer.prompt("você")
            c.post(f"/api/personas/{uuid_p}/chat", json={"texto": texto})
            limite = time.monotonic() + 600
            while time.monotonic() < limite:
                time.sleep(1)
                conversa = c.get(f"/api/personas/{uuid_p}/chat").json()
                for m in conversa[vistos:]:
                    if m["papel"] != "entrada":
                        typer.echo(f"{'→' if m['papel'] == 'ferramenta' else persona}: {m['texto']}")
                vistos = len(conversa)
                if (
                    c.get(f"/api/personas/{uuid_p}").json()["estado"].get("status") in ("ociosa", "aguardando_ordens")
                    and conversa
                ):
                    break


@app.command()
def conectar(
    ferramenta: Annotated[str, typer.Argument(help="claude ou cursor.")],
    projeto: Annotated[
        Path | None, typer.Option(help="Instala skills e commands só neste projeto, em vez de no seu usuário.")
    ] = None,
    porta: Annotated[int | None, typer.Option(help="Porta do serve (padrão: a do registro).")] = None,
    sem_mcp: Annotated[bool, typer.Option("--sem-mcp", help="Não registra o MCP de administração.")] = False,
) -> None:
    """Instala as skills e os commands /df-* no Claude Code ou no Cursor e registra o MCP de administração."""
    from dark_factory.admin.conectar import FERRAMENTAS, instalar_arquivos, registrar_mcp_claude, registrar_mcp_cursor

    if ferramenta not in FERRAMENTAS:
        typer.secho("use: dark-factory conectar claude | cursor", fg="red", err=True)
        raise typer.Exit(1)
    alvo = FERRAMENTAS[ferramenta]
    destino = (projeto.resolve() if projeto else Path.home()) / alvo.pasta_usuario
    instalados = instalar_arquivos(ferramenta, destino)
    typer.echo(f"{len(instalados)} skills e commands instalados em {destino}")
    if not sem_mcp:
        url = f"{_url_base(porta)}/admin/{token_admin()}"
        if ferramenta == "cursor":
            registrar_mcp_cursor(Path.home() / ".cursor" / "mcp.json", url)
            typer.echo("MCP dark-factory-admin registrado em ~/.cursor/mcp.json")
        elif shutil.which("claude") and registrar_mcp_claude(url):
            typer.echo("MCP dark-factory-admin registrado no Claude Code (escopo de usuário)")
        else:
            typer.secho("Não consegui registrar o MCP; rode o comando de `dark-factory admin-token`.", fg="yellow")
    typer.echo(f"Reinicie o {alvo.nome}. Experimente /df-status com a fábrica no ar (dark-factory serve).")


@app.command("admin-token")
def admin_token(
    novo: Annotated[bool, typer.Option(help="Gera um token novo (invalida o anterior).")] = False,
    porta: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Mostra como registrar o MCP de administração no seu Claude Code."""
    token = token_admin(novo)
    typer.echo(f"Token em {caminho_token_admin()} (permissão 0600).")
    typer.echo(f"claude mcp add --transport http dark-factory-admin {_url_base(porta)}/admin/{token}")
