"""`dark-factory knowledge ...`: query, check and promote a factory's knowledge from the terminal."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

import typer
from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.admin.factories import resolve_factory
from dark_factory.knowledge.tools import KnowledgeTools

knowledge_app = typer.Typer(help="Query and look after the factory knowledge.", no_args_is_help=True)
FactoryOption = Annotated[str | None, typer.Option("--factory", "-f", help="Registered name or folder of the factory.")]


def _knowledge(ref: str | None) -> KnowledgeTools:
    try:
        return KnowledgeTools(resolve_factory(ref))
    except LookupError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


def _run(action: Callable[[KnowledgeTools], str], ref: str | None) -> None:
    try:
        typer.echo(action(_knowledge(ref)))
    except ToolError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


@knowledge_app.command("search")
def search(
    question: str,
    kind: Annotated[str | None, typer.Option(help="rule, entity, component, pattern...")] = None,
    region: Annotated[str | None, typer.Option(help="knowledge, agents, repo or kb:<name>.")] = None,
    factory: FactoryOption = None,
) -> None:
    """Search knowledge (notes, agents, external knowledge bases and repository docs)."""
    typer.echo(_knowledge(factory).search(question, kind, region))


@knowledge_app.command("show")
def show(node: str, factory: FactoryOption = None) -> None:
    """Show a node with its outgoing and incoming relations."""
    _run(lambda c: c.read(node), factory)


@knowledge_app.command("neighbors")
def show_neighbors(
    node: str,
    relation: Annotated[str | None, typer.Option(help="Only one relation kind.")] = None,
    depth: Annotated[int, typer.Option(min=1, max=3)] = 1,
    factory: FactoryOption = None,
) -> None:
    """What is linked to a node, up to 3 hops."""
    _run(lambda c: c.show_neighbors(node, relation, depth), factory)


@knowledge_app.command("path")
def show_path(source: str, target: str, factory: FactoryOption = None) -> None:
    """The shortest path between two nodes."""
    _run(lambda c: c.show_path(source, target), factory)


@knowledge_app.command("lint")
def lint(factory: FactoryOption = None) -> None:
    """Knowledge errors and gaps. Exits with code 1 on errors (broken link, vocabulary)."""
    report = _knowledge(factory).report()
    typer.echo(report.text())
    if not report.clean:
        raise typer.Exit(1)


@knowledge_app.command("map-code")
def map_code(factory: FactoryOption = None) -> None:
    """Build the code/ region from Graphify, if it is installed (uv tool install graphifyy)."""
    _run(lambda c: c.map_code("owner"), factory)


@knowledge_app.command("promote")
def promote(
    node: str,
    target: Annotated[
        str, typer.Option("--to", help="Folder of a factory external knowledge base (external_knowledge).")
    ],
    factory: FactoryOption = None,
) -> None:
    """Move a knowledge note to a shared knowledge base and rewrite the links to it."""
    _run(lambda c: c.promote("owner", node, target), factory)
