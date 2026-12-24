"""`dark-factory cerebro ...`: consultar, verificar e promover o cérebro de uma fábrica pelo terminal."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import typer
from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.admin.fabricas import resolver_fabrica
from dark_factory.brain.ferramentas import FerramentasCerebro

cerebro_app = typer.Typer(help="Consultar e cuidar do cérebro da fábrica.", no_args_is_help=True)
OpcFabrica = Annotated[str | None, typer.Option("--fabrica", "-f", help="Nome registrado ou pasta da fábrica.")]


def _cerebro(ref: str | None) -> FerramentasCerebro:
    try:
        return FerramentasCerebro(resolver_fabrica(ref))
    except LookupError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


def _executar(acao: Callable[[FerramentasCerebro], str], ref: str | None) -> None:
    try:
        typer.echo(acao(_cerebro(ref)))
    except ToolError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


@cerebro_app.command("buscar")
def buscar(
    pergunta: str,
    tipo: Annotated[str | None, typer.Option(help="regra, entidade, componente, padrao...")] = None,
    regiao: Annotated[str | None, typer.Option(help="cerebro, personas, repo ou kb:<nome>.")] = None,
    fabrica: OpcFabrica = None,
) -> None:
    """Busca no cérebro (notas, personas, KBs externas e documentação do repositório)."""
    typer.echo(_cerebro(fabrica).buscar(pergunta, tipo, regiao))


@cerebro_app.command("ver")
def ver(no: str, fabrica: OpcFabrica = None) -> None:
    """Mostra um nó com as relações de saída e de entrada."""
    _executar(lambda c: c.ler(no), fabrica)


@cerebro_app.command("vizinhos")
def ver_vizinhos(
    no: str,
    relacao: Annotated[str | None, typer.Option(help="Só um tipo de relação.")] = None,
    profundidade: Annotated[int, typer.Option(min=1, max=3)] = 1,
    fabrica: OpcFabrica = None,
) -> None:
    """O que está ligado a um nó, até 3 saltos."""
    _executar(lambda c: c.ver_vizinhos(no, relacao, profundidade), fabrica)


@cerebro_app.command("caminho")
def ver_caminho(de: str, ate: str, fabrica: OpcFabrica = None) -> None:
    """O caminho mais curto entre dois nós."""
    _executar(lambda c: c.ver_caminho(de, ate), fabrica)


@cerebro_app.command("lint")
def lint(fabrica: OpcFabrica = None) -> None:
    """Erros e lacunas do cérebro. Sai com código 1 se houver erro (link quebrado, vocabulário)."""
    relatorio = _cerebro(fabrica).relatorio()
    typer.echo(relatorio.texto())
    if not relatorio.limpo:
        raise typer.Exit(1)


@cerebro_app.command("mapear-codigo")
def mapear_codigo(fabrica: OpcFabrica = None) -> None:
    """Monta a região codigo/ a partir do Graphify, se ele estiver instalado (uv tool install graphifyy)."""
    _executar(lambda c: c.mapear_codigo("dono"), fabrica)


@cerebro_app.command("promover")
def promover(
    no: str,
    para: Annotated[str, typer.Option("--para", help="Pasta de uma KB externa da fábrica (kbs_externas).")],
    fabrica: OpcFabrica = None,
) -> None:
    """Move uma nota do cérebro para uma KB comum e reescreve os links para ela."""
    _executar(lambda c: c.promover("dono", no, para), fabrica)
