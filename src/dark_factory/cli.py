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

from dark_factory.admin.factories import admin_token_path, create_factory, resolve_factory, token_admin
from dark_factory.admin.service import AdminService, InvalidManagement
from dark_factory.catalog.roles import Catalog, RoleNotFound
from dark_factory.cli_knowledge import knowledge_app
from dark_factory.domain.models import Priority, Provider, RoleCatalog
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.providers.base import AGENT_VARIABLE
from dark_factory.providers.isolation import (
    IsolationLevel,
    IsolationUnavailable,
    check_sandbox_available,
    effective_level,
    require,
)
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NotFound, now
from dark_factory.store.migration import open_factory

app = typer.Typer(
    help="Dark Factory: a factory of AI coding agents with a hierarchy, worktrees and git.", no_args_is_help=True
)
factory_app = typer.Typer(help="Create and list factories.", no_args_is_help=True)
agent_app = typer.Typer(help="Manage agents.", no_args_is_help=True)
role_app = typer.Typer(help="View and edit roles.", no_args_is_help=True)
app.add_typer(factory_app, name="factory")
app.add_typer(agent_app, name="agent")
app.add_typer(role_app, name="role")
app.add_typer(knowledge_app, name="knowledge")

FactoryOption = Annotated[str | None, typer.Option("--factory", "-f", help="Registered name or folder of the factory.")]


def _factory(ref: str | None) -> FactoryStore:
    try:
        return resolve_factory(ref)
    except LookupError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc


def _agent_uuid(store: FactoryStore, ref: str) -> str:
    for p in store.list_agents():
        if ref.lower() in (p.uuid.lower(), p.name.lower()):
            return p.uuid
    typer.secho(f"agent '{ref}' does not exist", fg="red", err=True)
    raise typer.Exit(1)


def _url_base(port: int | None) -> str:
    return f"http://127.0.0.1:{port or registry.load().ui_port}"


# ---------------------------------------------------------------- agent guard
FORBIDDEN_IN_SESSION = {"serve", "init", "stop", "new"}


def _refuse_inside_agent(ctx: typer.Context) -> None:
    """An agent cannot start, create or stop factories: only the owner does that."""
    if os.environ.get(AGENT_VARIABLE) and ctx.invoked_subcommand in FORBIDDEN_IN_SESSION:
        typer.echo(f"{ctx.command_path} {ctx.invoked_subcommand} cannot run inside an agent session.", err=True)
        raise typer.Exit(2)


@app.callback()
def principal(ctx: typer.Context) -> None:
    """Dark Factory: a local factory of AI coding agents."""
    _refuse_inside_agent(ctx)


@factory_app.callback()
def factories(ctx: typer.Context) -> None:
    """Create and list factories."""
    _refuse_inside_agent(ctx)


# ---------------------------------------------------------------- setup
@app.command()
def init() -> None:
    """Prepares DARK_FACTORY_HOME (factory registry and admin MCP token)."""
    home = registry.home()
    home.mkdir(parents=True, exist_ok=True)
    if not (home / "FACTORIES.md").exists():
        registry.save(registry.Registry())
    token_admin()
    typer.echo(f"Ready: {home}\nNext step: dark-factory factory new <folder> --name <name> --repo <url-or-path>")


@factory_app.command("new")
def factory_new(
    folder: Path,
    name: Annotated[str, typer.Option(help="Factory name.")],
    repo: Annotated[str, typer.Option(help="URL or path of the target repository.")],
    branch: Annotated[str, typer.Option(help="Base branch of the target.")] = "main",
    catalog: Annotated[
        list[str] | None, typer.Option(help="provider:folder of roles, e.g. claude:~/.claude/agents")
    ] = None,
    budget: Annotated[float | None, typer.Option(help="Budget in US$ (the factory pauses when it is reached).")] = None,
    checks: Annotated[
        str | None,
        typer.Option(help='Command that must pass before integrating and merging, e.g. "uv run pytest -q".'),
    ] = None,
    team: Annotated[
        str | None,
        typer.Option(help="Team template: feature, bugfix or refactor (see dark-factory factory teams)."),
    ] = None,
    language: Annotated[
        str | None, typer.Option(help="Language the agents write in, e.g. en, pt-BR (default: the system's).")
    ] = None,
) -> None:
    """Creates a factory: a folder with its own git, a clone of the target, a Supervisor and a Reviewer."""
    from dark_factory.admin.quickstart import system_language

    catalogs = []
    for item in catalog or []:
        provider, _, path = item.partition(":")
        catalogs.append(RoleCatalog(Provider(provider), path))
    try:
        store = asyncio.run(
            create_factory(
                folder, name, repo, branch, tuple(catalogs), budget, checks, team, language or system_language()
            )
        )
    except (FileExistsError, OSError, RuntimeError, ValueError, InvalidManagement) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Factory '{name}' created in {store.root}\nStart it with: dark-factory serve --factory {store.root}")


@app.command()
def quickstart(
    repo: Annotated[str | None, typer.Option(help="URL or path of the target repository.")] = None,
    name: Annotated[str | None, typer.Option(help="Factory name.")] = None,
    folder: Annotated[Path | None, typer.Option(help="Where to create the factory.")] = None,
    team: Annotated[str | None, typer.Option(help="Team template: feature, bugfix or refactor.")] = None,
    checks: Annotated[str | None, typer.Option(help="Test command that must pass.")] = None,
    budget: Annotated[float | None, typer.Option(help="Budget in US$.")] = None,
    isolation: Annotated[str | None, typer.Option(help="none, rules or sandbox.")] = None,
    language: Annotated[
        str | None, typer.Option(help="Language the agents write in, e.g. en, pt-BR (default: the system's).")
    ] = None,
    connect_to: Annotated[
        str | None, typer.Option("--connect", help="claude, cursor or none: where to install the skills and the MCP.")
    ] = None,
    sample_request: Annotated[
        bool | None, typer.Option("--sample-request/--no-sample-request", help="Submits a sample request.")
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", help="Accepts the default for everything not given as an option.")
    ] = False,
    detect: Annotated[bool, typer.Option("--detect", help="Only shows what was detected; creates nothing.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="With --detect, prints JSON.")] = False,
) -> None:
    """Guided first run: asks the minimum, detects the checks and creates a factory ready for requests."""
    from dark_factory.admin import quickstart as qs

    if detect:
        data = qs.detect(repo)
        if as_json:
            typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for key, value in data.items():
                typer.echo(f"{key}: {value}")
        return

    def choose(datum: Any, question: str, default: Any, **kw: Any) -> Any:
        if datum is not None:
            return datum
        if yes:
            return default
        return typer.prompt(question, default=default, **kw)

    repo_default = str(Path.cwd()) if (Path.cwd() / ".git").exists() else None
    repo = choose(repo, "Target repository (URL or path)", repo_default)
    if not repo:
        typer.secho("Give the target repository with --repo.", fg="red", err=True)
        raise typer.Exit(1)
    detected = qs.detect(repo)
    detected_checks = detected["checks"]
    if detected_checks and checks is None and not yes:
        typer.echo(f"Test commands detected: {', '.join(detected_checks)}")
    name = choose(name, "Factory name", qs.repo_name(repo))
    plan = qs.Plan(
        repo=repo,
        name=name,
        folder=Path(choose(folder, "Factory folder", str(qs.default_folder(name)))).expanduser(),
        team=choose(
            team,
            "Team template (feature, bugfix, refactor)",
            qs.DEFAULT_TEAM,
        ),
        checks=choose(checks, "Test command (empty: no checks)", detected_checks[0] if detected_checks else "") or None,
        budget=choose(budget, "Budget in US$", qs.DEFAULT_BUDGET, type=float) or None,
        isolation=choose(isolation, "Isolation (none, rules, sandbox)", "rules"),
        language=choose(language, "Language the agents write in", detected["defaults"]["language"]),
        connect=choose(connect_to, "Connect to which tool (claude, cursor, none)", detected["defaults"]["connect"]),
        sample_request=bool(choose(sample_request, "Submit a sample request?", True, type=bool)),
    )
    if plan.connect not in ("claude", "cursor", "none"):
        typer.secho("--connect accepts claude, cursor or none.", fg="red", err=True)
        raise typer.Exit(1)
    typer.echo(
        f"\nCreating '{plan.name}' in {plan.folder}\n  target: {plan.repo}\n  team: {plan.team}"
        f"\n  checks: {plan.checks or 'detect in the clone'}\n  budget: "
        f"{'no budget' if plan.budget is None else f'US$ {plan.budget:g}'}\n  isolation: {plan.isolation}"
        f"\n  language: {plan.language}"
    )
    try:
        store = asyncio.run(qs.run(plan))
    except (FileExistsError, OSError, RuntimeError, ValueError, InvalidManagement) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    f = store.load_factory()
    typer.echo(f"✓ factory created; checks: {f.checks.command if f.checks else 'none (set checks in FACTORY.md)'}")
    if plan.connect != "none":
        connect(plan.connect, project=None, port=None, no_mcp=False)
    with contextlib.suppress(typer.Exit):
        doctor(factory=str(store.root))
    if plan.sample_request:
        typer.echo("✓ sample request submitted; the Supervisor gets it when the factory starts")
    typer.echo(f"\nStart the factory with: dark-factory serve -f {store.root}")


@factory_app.command("teams")
def factory_teams() -> None:
    """Ready-made team templates for --team."""
    from dark_factory.admin.team_templates import list_teams

    for m in list_teams():
        team = ", ".join(f"{p['name']} ({p['title']})" for p in m.agents)
        typer.echo(f"{m.name}: {m.description}\n  {team}")


@factory_app.command("list")
def factory_list() -> None:
    """Factories registered on this machine."""
    for root in registry.load().factories:
        if (root / "FACTORY.md").exists():
            f = open_factory(root).load_factory()
            typer.echo(f"{f.name}\t{root}\t{f.target_repo}")


@app.command()
def serve(factory: FactoryOption = None, port: Annotated[int | None, typer.Option(help="Local port.")] = None) -> None:
    """Starts the factory: orchestrator, UI, API, factory MCP and admin MCP on 127.0.0.1."""
    import uvicorn

    from dark_factory.admin.mcp_admin import create_admin_mcp
    from dark_factory.api.app import with_mcp
    from dark_factory.host_svc import choose_host
    from dark_factory.mcp_server.server import create_mcp_server
    from dark_factory.orchestrator.processes import ServeRecord, close_orphan_sessions
    from dark_factory.orchestrator.runtime import Orchestrator
    from dark_factory.orchestrator.spec_flow import SpecFlow
    from dark_factory.providers import create_adapter

    store = _factory(factory)
    port = port or registry.load().ui_port
    record = ServeRecord(store.runtime)
    if (active := record.active()) is not None:
        typer.echo(
            f"This factory is already running (pid {active.pid}, port {active.port}). Use dark-factory stop.", err=True
        )
        raise typer.Exit(1)
    if orphans := close_orphan_sessions(store.runtime):
        typer.echo(f"Closed {len(orphans)} sessions left over from a previous serve.")
    level = IsolationLevel(store.load_committed_factory().isolation)
    team = [p for p in store.list_agents() if p.active]
    raised = [p for p in team if effective_level(level, p.provider.value) is IsolationLevel.SANDBOX]
    try:
        require(level)
        if raised and level is not IsolationLevel.SANDBOX:
            require(IsolationLevel.SANDBOX)
    except IsolationUnavailable as exc:
        names = ", ".join(f"{p.name} ({p.provider.value})" for p in raised)
        why = (
            f" (needed by {names}: the provider's file tools ignore rules)"
            if level is not IsolationLevel.SANDBOX
            else ""
        )
        typer.secho(f"{exc}{why}", fg="red", err=True)
        raise typer.Exit(1) from exc
    if downgraded := [
        f"{p.name} ({p.provider.value})"
        for p in team
        if effective_level(level, p.provider.value) is IsolationLevel.RULES and level is IsolationLevel.SANDBOX
    ]:
        typer.secho(
            f"Warning: {', '.join(downgraded)} run at level 'rules', not '{level.value}': the provider has no sandbox "
            "of its own, and an allowed shell command can still read outside the folder. See docs/ISOLATION.md.",
            fg="yellow",
            err=True,
        )
    if (store.root / "repo" / "HEAD").exists() and (moved := asyncio.run(Worktrees(store.root).migrate_layout())):
        typer.echo(f"{moved} worktree(s) moved to the per-agent layout (worktrees/<agent>/<spec>).")
    orch = Orchestrator.build(
        store,
        f"http://127.0.0.1:{port}/mcp",
        lambda p: create_adapter(p.provider),
        lambda o: SpecFlow(
            o.store, o.worktrees, choose_host(o.store.load_factory()), o.mailbox, o.events, o.integration
        ),
    )
    asgi = with_mcp(orch, create_mcp_server(orch.tools, orch.tokens), create_admin_mcp(orch, token_admin()))
    typer.echo(f"Dark Factory · {store.load_factory().name} → http://127.0.0.1:{port}")
    # live sessions keep connections to the MCP open; without a deadline, shutdown would wait for them forever
    record.register(port)
    try:
        uvicorn.run(asgi, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=5)
    finally:
        record.remove()
        close_orphan_sessions(store.runtime)


@app.command()
def status(
    factory: FactoryOption = None,
    all_items: Annotated[bool, typer.Option("--all", help="Includes merged specs.")] = False,
    spec: Annotated[str | None, typer.Option(help="Shows the tasks of a spec (e.g. SPEC-003).")] = None,
    line: Annotated[bool, typer.Option("--timeline", help="With --spec, also shows the timeline.")] = False,
    factories: Annotated[
        bool, typer.Option("--factories", help="One line per factory on this machine, with the total.")
    ] = False,
) -> None:
    """Factory overview: state, team, open specs and requests. Works with the factory stopped.
    Without -f and with several factories registered, shows the table of all of them (like --factories)."""
    from dark_factory.admin.dashboard import set_summary, table
    from dark_factory.admin.overview import Live, overview, spec_detail, timeline
    from dark_factory.admin.routing import registered
    from dark_factory.orchestrator.processes import ServeRecord

    if factories or (factory is None and not spec and len(registered()) > 1):
        typer.echo(table(set_summary()))
        return
    store = _factory(factory)
    if spec:
        try:
            typer.echo(spec_detail(store, spec.upper()))
            if line:
                typer.echo("\n" + timeline(store, spec.upper()))
        except NotFound:
            typer.secho(f"Spec {spec} does not exist.", fg="red", err=True)
            raise typer.Exit(1) from None
        return
    live = None
    if (active := ServeRecord(store.runtime).active()) is not None:
        try:
            r = httpx.get(f"http://127.0.0.1:{active.port}/api/factory", timeout=5).json()
            agents = httpx.get(f"http://127.0.0.1:{active.port}/api/agents", timeout=5).json()
            live = Live(r["paused"], r["reason"], r["total_cost_usd"], {p["uuid"]: p["state"] for p in agents})
        except (httpx.HTTPError, KeyError, ValueError):
            live = None
    typer.echo(overview(store, live, all_items))


@app.command()
def metrics(
    factory: FactoryOption = None,
    since: Annotated[str | None, typer.Option(help="Window: 7d, 24h or 30m. Without it, since the beginning.")] = None,
) -> None:
    """Metrics by agent, model and provider: completed, returns, approvals, cost and time per task.
    Reads the factory files; works with the factory stopped."""
    from dark_factory.telemetry.metrics import Metrics, interval, report

    store = _factory(factory)
    try:
        cut_off = interval(since)
    except ValueError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(2) from None
    typer.echo(report(Metrics(store.runtime, store.list_agents()).compute(cut_off)))


@app.command("report")
def delivery_report(
    factory: FactoryOption = None,
    period: Annotated[str | None, typer.Option(help="7d, 30d, 90d, a date (YYYY-MM-DD) or 'all'.")] = "30d",
    until: Annotated[str | None, typer.Option(help="End of the period (YYYY-MM-DD). Without it, now.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Prints JSON (the API shape).")] = False,
    as_csv: Annotated[bool, typer.Option("--csv", help="Prints CSV: one line per delivered spec.")] = False,
) -> None:
    """Delivery report for the period, in Markdown: delivered specs (by merge date), PRs, first-review approval,
    median request → merge, cost, where spec time goes and the table of specs. Reads the factory files; works with
    the factory stopped. For everything, use --period all."""
    from dark_factory.admin.report import period_of, read_report, report_csv, report_markdown

    store = _factory(factory)
    try:
        window = period_of(None if period in (None, "", "all") else period, until, now())
    except ValueError as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(2) from None
    data = read_report(store, window, now())
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
    elif as_csv:
        typer.echo(report_csv(data), nl=False)
    else:
        typer.echo(report_markdown(data, store.load_factory().name), nl=False)


@app.command()
def board(
    factory: FactoryOption = None,
    in_progress_only: Annotated[bool, typer.Option("--in-progress", help="Only the In progress column.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Prints JSON (the same shape as GET /api/board).")] = False,
) -> None:
    """Task board of the open specs: To do, In progress, Blocked and Done, with time in the column and what is
    stalled. With serve running, also shows the running checks; otherwise it reads the files."""
    from dark_factory.admin.board import board_text, read_board
    from dark_factory.orchestrator.processes import ServeRecord

    store = _factory(factory)
    data: dict[str, Any] | None = None
    if (active := ServeRecord(store.runtime).active()) is not None:
        try:
            answer = httpx.get(f"http://127.0.0.1:{active.port}/api/board", timeout=5)
            answer.raise_for_status()  # an old serve without /api/board falls back to reading the files
            data = answer.json()
        except (httpx.HTTPError, ValueError):
            data = None
    if data is None:
        data = read_board(store, {}, now()).as_dict()
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2) if as_json else board_text(data, in_progress_only))


@app.command()
def approve(
    spec: Annotated[str, typer.Argument(help="Spec awaiting the owner, e.g. SPEC-003.")],
    factory: FactoryOption = None,
    reject: Annotated[
        list[str] | None, typer.Option("--reject", help="Rejects with this reason (repeat for several).")
    ] = None,
) -> None:
    """Owner approval mode: approves the spec's merge or rejects it with reasons. Needs the factory running."""
    from dark_factory.orchestrator.processes import ServeRecord

    store = _factory(factory)
    if (active := ServeRecord(store.runtime).active()) is None:
        typer.secho("The factory must be running (dark-factory serve).", fg="red", err=True)
        raise typer.Exit(1)
    body = {"approve": not reject, "reasons": reject or []}
    r = httpx.post(f"http://127.0.0.1:{active.port}/api/specs/{spec}/approval", json=body, timeout=120)
    if r.status_code != 200:
        typer.secho(r.json().get("detail", r.text), fg="red", err=True)
        raise typer.Exit(1)
    data = r.json()
    extra = f" · fix tasks: {', '.join(data['tasks'])}" if data["tasks"] else ""
    typer.echo(f"{spec.upper()}: {data['status']}{extra}")


spec_app = typer.Typer(help="Operate specs.", no_args_is_help=True)
app.add_typer(spec_app, name="spec")


@spec_app.command("raise-budget")
def spec_raise_budget(
    spec: Annotated[str, typer.Argument(help="Spec blocked by its budget, e.g. SPEC-003.")],
    amount: Annotated[float, typer.Option("--amount", help="How much to add to the spec's budget, in US$.")],
    factory: FactoryOption = None,
) -> None:
    """Adds to the spec's budget; once under the new budget, it moves again. With the factory running, goes through
    the API."""
    from dark_factory.orchestrator.budget import Budget, InvalidBudget
    from dark_factory.orchestrator.events import EventBus
    from dark_factory.orchestrator.mailbox import Mailbox
    from dark_factory.orchestrator.processes import ServeRecord
    from dark_factory.telemetry.index import Telemetry

    store = _factory(factory)
    spec = spec.upper()
    if (active := ServeRecord(store.runtime).active()) is not None:
        r = httpx.post(
            f"http://127.0.0.1:{active.port}/api/specs/{spec}/raise-budget", json={"more_usd": amount}, timeout=30
        )
        if r.status_code != 200:
            typer.secho(r.json().get("detail", r.text), fg="red", err=True)
            raise typer.Exit(1)
        limit_usd, blocked = r.json()["budget_usd"], r.json()["budget_blocked"]
    else:
        budget = Budget(store, Telemetry.load(store.runtime), Mailbox(store.runtime), EventBus())
        try:
            limit_usd = budget.raise_budget(spec, amount)
        except (InvalidBudget, NotFound) as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from None
        blocked = store.get_spec(spec).budget_blocked
    situation = "still blocked (spending is still over the budget)" if blocked else "released"
    typer.echo(f"{spec}: budget now US$ {limit_usd:.2f}; {situation}.")


@spec_app.command("history")
def spec_history(
    spec: Annotated[str, typer.Argument(help="Spec id, e.g. SPEC-012.")],
    factory: FactoryOption = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Prints JSON (the same shape as GET /api/specs/X/history).")
    ] = False,
) -> None:
    """Everything that happened in the spec: numbers, stages, tasks and commits (current and replaced ones, with the
    reason). Reads the factory files; works with the factory stopped and after the merge."""
    from dark_factory.admin.history import history_text, read_history

    store = _factory(factory)
    try:
        data = read_history(store, spec.upper(), now())
    except NotFound:
        typer.secho(f"Spec {spec} does not exist.", fg="red", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2) if as_json else history_text(data))


@app.command()
def dashboard(port: Annotated[int, typer.Option(help="Local port of the dashboard.")] = 7799) -> None:
    """Read-only dashboard of every factory on this machine: state, specs, what awaits the owner and spending."""
    import uvicorn

    from dark_factory.admin.dashboard import create_dashboard_app

    typer.echo(f"Dashboard at http://127.0.0.1:{port} (Ctrl+C to quit)")
    uvicorn.run(create_dashboard_app(), host="127.0.0.1", port=port, log_level="warning")


@app.command()
def migrate(
    factory: FactoryOption = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Lists what would change, without changing it.")] = False,
) -> None:
    """Moves a factory from the 0.6 format (Portuguese names) to the 0.7 format. Opening a factory does it too."""
    from dark_factory.admin.factories import factory_root
    from dark_factory.store.migration import MigrationError
    from dark_factory.store.migration import migrate as run_migration

    try:
        report = run_migration(factory_root(factory), dry_run=dry_run)
    except (LookupError, MigrationError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    if not report.changed:
        typer.echo("Nothing to migrate: the factory is already in the 0.7 format.")
        return
    for line in report.moved + [f"rewrite {f}" for f in report.rewritten]:
        typer.echo(f"  {line}")
    for folder in report.connections:
        typer.echo(f"  reinstall skills and commands in {folder}")
    for notice in report.notices:
        typer.secho(f"  ! {notice}", fg="yellow")
    typer.echo("Dry run: nothing changed." if dry_run else "✓ migrated (commit: migrate to 0.7 format)")


@app.command("notify-test")
def notify_test(factory: FactoryOption = None) -> None:
    """Sends a sample notice to each notification destination of the factory and reports what happened to each."""
    from dark_factory.notify.notifier import Notice, send

    store = _factory(factory)
    f = store.load_factory()
    if not f.notifications:
        typer.echo("No destinations under notifications in FACTORY.md.")
        raise typer.Exit(1)
    notice = Notice("test", f"[{f.name}] Notification test", "If you are reading this, the destination works.")
    failed = False
    for destination in f.notifications:
        reason = asyncio.run(send(destination, notice))
        failed = failed or reason is not None
        typer.echo(
            f"{'✓' if reason is None else '✗'} {destination.kind} ({destination.url_env})"
            f"{': ' + reason if reason else ''}"
        )
    raise typer.Exit(1 if failed else 0)


@app.command()
def stop(factory: FactoryOption = None) -> None:
    """Stops this factory's serve (SIGTERM, then SIGKILL after 15 s) and closes any leftover sessions."""
    from dark_factory.orchestrator.processes import ServeRecord, close_orphan_sessions

    store = _factory(factory)
    stopped = ServeRecord(store.runtime).stop()
    orphans = close_orphan_sessions(store.runtime)
    if not stopped and not orphans:
        typer.echo("The factory is not running.")
        return
    typer.echo("Factory stopped." + (f" {len(orphans)} orphan sessions closed." if orphans else ""))


PROVIDER_BY_CLI = {
    "claude": "claude",
    "cursor (agent)": "cursor",
    "opencode": "opencode",
    "antigravity (agy)": "antigravity",
}
CODE_VERSIONS = {"claude": "2.1", "cursor": "2026.12", "opencode": "1.17", "antigravity": "1.6"}
"""Versions the adapters were written against; they apply until `check-providers` runs on the machine."""


def _major_minor(text: str) -> str | None:
    found = re.search(r"\d+\.\d+", text)
    return found.group(0) if found else None


def version_notice(name: str, output: str) -> str | None:
    """The CLIs' stream format changes between versions; warns when the installed one differs from the validated one
    (the one saved by `check-providers` on this machine or, without it, the one in the code)."""
    from dark_factory.providers.contract import read_validated

    provider = PROVIDER_BY_CLI.get(name)
    found = _major_minor(output)
    if provider is None or found is None:
        return None
    verified = read_validated().get(provider, {}).get("version")
    reference = _major_minor(verified) if verified else CODE_VERSIONS[provider]
    if found == reference:
        return None
    source = "on this machine" if verified else "in the code"
    return (
        f"! {name}: validated with {reference}.x ({source}); with {found} the stream format may have changed. "
        "Run dark-factory check-providers"
    )


@app.command("check-providers")
def check_providers(
    provider: Annotated[
        str | None, typer.Option(help="claude, cursor, opencode or antigravity; without it, every installed one.")
    ] = None,
) -> None:
    """Runs a minimal real turn on each installed provider CLI, resumes the session and checks the stream and the
    cost. Spends a few cents per provider. The version that passes is saved and becomes the one doctor compares."""
    import tempfile

    from dark_factory.providers.contract import DEFAULT_BINARY, check, write_validated

    targets = [Provider(provider)] if provider else list(Provider)
    failed = False
    for p in targets:
        if not shutil.which(DEFAULT_BINARY[p]):
            typer.echo(f"· {p.value}: {DEFAULT_BINARY[p]} not installed, skipped")
            continue
        with tempfile.TemporaryDirectory(prefix="df-check-") as folder:
            v = asyncio.run(check(p, Path(folder)))
        if v.ok:
            write_validated(v)
            cost = f"US$ {v.cost_usd:.4f}" if v.cost_usd else "cost not reported by the CLI"
            typer.echo(f"✓ {p.value} {v.version}: stream and resume ok, {cost}")
            continue
        failed = True
        typer.echo(f"✗ {p.value} {v.version}:")
        for problem in v.problems:
            typer.echo(f"  - {problem}")
    raise typer.Exit(1 if failed else 0)


@app.command()
def doctor(factory: FactoryOption = None) -> None:
    """Checks dependencies (git, claude, cursor, opencode, agy, gh, az) and the health of the factories."""
    ok = True
    for name, args, required in (
        ("git", ["git", "--version"], True),
        ("claude", ["claude", "--version"], True),
        ("cursor (agent)", ["agent", "--version"], False),
        ("opencode", ["opencode", "--version"], False),
        ("antigravity (agy)", ["agy", "--version"], False),
        ("gh", ["gh", "--version"], False),
        ("az", ["az", "version", "--output", "tsv"], False),
    ):
        binary = shutil.which(args[0])
        if not binary:
            typer.echo(f"{'✗' if required else '·'} {name}: not found{'' if required else ' (optional)'}")
            ok = ok and not required
            continue
        try:
            output = subprocess.run(args, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()
        except (OSError, subprocess.SubprocessError):
            typer.echo(f"{'✗' if required else '·'} {name}: {binary} did not answer {' '.join(args[1:])}")
            ok = ok and not required
            continue
        typer.echo(f"✓ {name}: {output[0] if output else binary}")
        notice = version_notice(name, output[0] if output else "")
        if notice:
            typer.echo(notice)
    typer.echo(f"{'✓' if admin_token_path().exists() else '✗'} admin token ({admin_token_path()})")
    sandbox = check_sandbox_available()
    typer.echo(f"{'✓' if sandbox is None else '·'} system sandbox: {sandbox or 'available'}")
    stores = [_factory(factory)] if factory else [open_factory(p) for p in registry.load().factories]
    for store in stores:
        if not (store.root / "FACTORY.md").exists():
            typer.echo(f"✗ registered factory is missing: {store.root}")
            ok = False
            continue
        f = store.load_factory()
        problems = [
            m
            for m, failed in (
                ("no clone of the target (repo/)", not (store.root / "repo" / "HEAD").exists()),
                ("no Supervisor", not f.supervisor),
                ("no Reviewer", not f.reviewer),
            )
            if failed
        ]
        typer.echo(f"{'✓' if not problems else '✗'} {f.name}: {', '.join(problems) or 'ok'}")
        if f.checks is None:
            typer.echo(f"· {f.name}: no checks; integrations and merges are not verified (checks in FACTORY.md)")
        level = IsolationLevel(f.isolation)
        typer.echo(f"{'✓' if level is not IsolationLevel.NONE else '!'} {f.name}: isolation {level.value}")
        if level is IsolationLevel.SANDBOX and sandbox:
            typer.echo(
                f"✗ {f.name}: isolation 'sandbox' without a system sandbox; the factory will not start ({sandbox})"
            )
            problems.append("sandbox unavailable")
        for p in store.list_agents():
            effective = effective_level(level, p.provider.value)
            if p.active and effective is not level:
                typer.echo(
                    f"· {f.name}: {p.name} ({p.provider.value}) runs at '{effective.value}' (see docs/ISOLATION.md)"
                )
                if effective is IsolationLevel.SANDBOX and sandbox:
                    typer.echo(f"✗ {f.name}: {p.name} needs the system sandbox; the factory will not start ({sandbox})")
                    problems.append("sandbox unavailable")
        if store.factory_changed_outside():
            typer.echo(f"! {f.name}: FACTORY.md has uncommitted changes; the factory uses the committed version")
        ok = ok and not problems
    raise typer.Exit(0 if ok else 1)


# ---------------------------------------------------------------- requests
@app.command()
def request(
    title: Annotated[str, typer.Argument(help="The request in free text; the first line becomes the title.")],
    text: Annotated[str, typer.Option(help="Description, if the request is just the title.")] = "",
    file: Annotated[Path | None, typer.Option(help="Read the description from a file.")] = None,
    priority: Annotated[Priority, typer.Option(help="How urgent the request is.")] = Priority.NORMAL,
    factory: FactoryOption = None,
    new_project: Annotated[
        str | None, typer.Option("--new-project", help="First creates the repository and the factory with this name.")
    ] = None,
    host: Annotated[str, typer.Option(help="With --new-project: local, github or azure.")] = "local",
    azure: Annotated[str | None, typer.Option(help="With --host azure: org/project.")] = None,
    project_folder: Annotated[
        Path | None,
        typer.Option("--project-folder", help="Where to create the repository (default: ~/projects/<name>)."),
    ] = None,
    team: Annotated[str, typer.Option(help="With --new-project: the factory's team template.")] = "feature",
) -> None:
    """Submits a request. Without -f, it goes to the factory named in the text, the one for the current folder or
    the only one; when in doubt, it asks. A cited issue (#12, a GitHub or Azure DevOps URL) goes into the request,
    and the PR closes it."""
    from dark_factory.admin.routing import AmbiguousFactory, resolve_destination
    from dark_factory.host_svc import choose_host
    from dark_factory.host_svc.base import HostError, cited_issue

    description = file.read_text(encoding="utf-8") if file else text
    title = title.strip().splitlines()[0][:100] if title.strip() else "Request"
    body = description or title
    if new_project:
        store = _create_project(new_project, host, azure, project_folder, team)
    else:
        try:
            store = resolve_destination(f"{title}\n{description}", factory, Path.cwd())
        except AmbiguousFactory as exc:
            store = _ask_factory(exc.candidates)
        except LookupError as exc:
            typer.secho(str(exc), fg="red", err=True)
            raise typer.Exit(1) from exc
    number = cited_issue(f"{title}\n{description}")
    if number:
        try:
            issue = asyncio.run(choose_host(store.load_factory()).read_issue(number))
        except HostError as exc:
            typer.secho(
                f"Could not read issue {number} ({exc}); the request goes on without a link.", fg="yellow", err=True
            )
            number = None
        else:
            if cited_issue(title) and len(title.split()) <= 2:  # the request was just the reference
                title = issue.title[:100] or title
            body = f"{body}\n\nIssue {number}: {issue.url}\n\n{issue.title}\n\n{issue.body}".strip()
    name = store.load_factory().name
    d = AdminService(store).submit_request(title, body, source="cli", priority=priority.value, issue=number)
    link_kind = f" (issue {number} linked: the PR will close it)" if number else ""
    typer.echo(f"Request submitted to factory {name}{link_kind}: {d.file}")


def _ask_factory(candidates: list[FactoryStore]) -> FactoryStore:
    if not candidates:
        typer.secho(
            "No factories registered. Create one with dark-factory quickstart, or use --new-project.",
            fg="red",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo("More than one factory can take the request:")
    for i, s in enumerate(candidates, 1):
        f = s.load_factory()
        typer.echo(f"  {i}. {f.name} ({f.target_repo})")
    try:
        choice: int = typer.prompt("Which one", type=int)
    except typer.Abort:  # no terminal (e.g. called by an assistant): the caller asks and repeats with -f
        typer.secho("Repeat with -f <factory name>.", fg="yellow", err=True)
        raise typer.Exit(2) from None
    if not 1 <= choice <= len(candidates):
        typer.secho("Invalid choice.", fg="red", err=True)
        raise typer.Exit(1)
    return candidates[choice - 1]


def _create_project(name: str, host: str, azure: str | None, folder: Path | None, team: str) -> FactoryStore:
    """New project: a repository (local, GitHub or Azure DevOps) and its factory, with the quickstart defaults."""
    from dark_factory.admin import quickstart as qs
    from dark_factory.admin.new_project import InvalidProject, create_repository

    destination = (folder or Path.home() / "projects" / qs.default_folder(name).name).expanduser()
    try:
        repo = create_repository(name, destination, host, azure)
        store = asyncio.run(qs.run(qs.Plan(repo=repo, name=name, folder=qs.default_folder(name), team=team)))
    except (InvalidProject, FileExistsError, OSError, RuntimeError, ValueError, InvalidManagement) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(
        f"✓ repository {repo}\n✓ factory {name} in {store.root}; start it with: dark-factory serve -f {store.root}"
    )
    return store


# ---------------------------------------------------------------- agents
@agent_app.command("list")
def agent_list(factory: FactoryOption = None) -> None:
    """The factory's agents."""
    store = _factory(factory)
    names = {p.uuid: p.name for p in store.list_agents()}
    for p in store.list_agents():
        manager = names.get(p.manager or "", "—")
        inactive = "" if p.active else "\tINACTIVE"
        typer.echo(f"{p.name}\t{p.title}\tmanager: {manager}\t{p.provider.value}/{p.model}\t{p.role}{inactive}")


@agent_app.command("hire")
def agent_hire(
    name: str,
    title: Annotated[str, typer.Option()],
    role: Annotated[str, typer.Option(help="Role: a catalog name or the path of a .md.")],
    model: Annotated[str, typer.Option()] = "claude-haiku-5-5",
    provider: Annotated[str, typer.Option(help="claude, cursor, opencode or antigravity.")] = "claude",
    manager: Annotated[str | None, typer.Option(help="Name or UUID of the manager.")] = None,
    skill: Annotated[list[str] | None, typer.Option()] = None,
    mcp: Annotated[list[str] | None, typer.Option()] = None,
    context: Annotated[int, typer.Option(help="Maximum context window.")] = 120_000,
    can_hire: Annotated[bool, typer.Option(help="Can hire reports.")] = False,
    factory: FactoryOption = None,
) -> None:
    """Hires an agent."""
    store = _factory(factory)
    try:
        p = AdminService(store).hire_agent(
            name=name,
            title=title,
            provider=provider,
            model=model,
            role=role,
            manager=_agent_uuid(store, manager) if manager else None,
            skills=skill or [],
            mcps=mcp or [],
            context_window_max=context,
            can_hire=can_hire,
        )
    except (InvalidManagement, RoleNotFound, ValueError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{p.name} hired ({p.uuid})")


@agent_app.command("edit")
def agent_edit(
    agent: str,
    title: Annotated[str | None, typer.Option()] = None,
    role: Annotated[str | None, typer.Option()] = None,
    model: Annotated[str | None, typer.Option()] = None,
    provider: Annotated[str | None, typer.Option()] = None,
    manager: Annotated[str | None, typer.Option()] = None,
    context: Annotated[int | None, typer.Option()] = None,
    can_hire: Annotated[bool | None, typer.Option()] = None,
    personality: Annotated[
        str | None, typer.Option(help="Tone, values, work style and collaboration (free text).")
    ] = None,
    factory: FactoryOption = None,
) -> None:
    """Edits an agent's fields; their memory is kept."""
    store = _factory(factory)
    changes = {
        k: v
        for k, v in {
            "title": title,
            "role": role,
            "model": model,
            "provider": provider,
            "manager": _agent_uuid(store, manager) if manager else None,
            "context_window_max": context,
            "can_hire": can_hire,
            "personality": personality,
        }.items()
        if v is not None
    }
    try:
        p = AdminService(store).edit_agent(_agent_uuid(store, agent), **changes)
    except (InvalidManagement, RoleNotFound, NotFound, ValueError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"{p.name} updated")


@agent_app.command("disable")
def agent_disable(agent: str, factory: FactoryOption = None) -> None:
    """Disables an agent (files and memory stay)."""
    store = _factory(factory)
    p = AdminService(store).edit_agent(_agent_uuid(store, agent), active=False)
    typer.echo(f"{p.name} disabled")


@agent_app.command("resume")
def agent_resume(agent: str, factory: FactoryOption = None) -> None:
    """Unsticks a stuck agent. With the factory running, the session resumes right away; otherwise, on the next
    serve."""
    from dark_factory.orchestrator.processes import ServeRecord
    from dark_factory.orchestrator.session_state import SessionStates

    store = _factory(factory)
    uuid_p = _agent_uuid(store, agent)
    active = ServeRecord(store.runtime).active()
    port = active.port if active else registry.load().ui_port
    url = f"http://127.0.0.1:{port}/api/agents/{uuid_p}/resume"
    try:
        r = httpx.post(url, timeout=30)
        r.raise_for_status()
        typer.echo(f"{agent} resumed")
    except httpx.HTTPError:
        SessionStates(store.runtime).update(uuid_p, stuck=False, reason=None, attempts=0)
        typer.echo(f"{agent} unstuck; the factory is not running, the session comes back on the next serve")


# ---------------------------------------------------------------- roles
@role_app.command("list")
def role_list(factory: FactoryOption = None) -> None:
    """Roles and who uses each one."""
    store = _factory(factory)
    agents = store.list_agents()
    for a in Catalog(store.load_factory()).list_all():
        used = ", ".join(p.name for p in Catalog.used_by(a, agents)) or "—"
        typer.echo(f"{a.name}\t{a.path}\tused by: {used}")


@role_app.command("show")
def role_show(role: str, factory: FactoryOption = None) -> None:
    """Shows a role's .md."""
    try:
        a = Catalog(_factory(factory).load_factory()).resolver(role)
    except RoleNotFound as exc:
        typer.secho(f"role '{role}' not found", fg="red", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"# {a.path}\n\n{a.text}")


@role_app.command("edit")
def role_edit(role: str, factory: FactoryOption = None) -> None:
    """Opens the role's .md in $EDITOR."""
    store = _factory(factory)
    try:
        a = Catalog(store.load_factory()).resolver(role)
    except RoleNotFound as exc:
        typer.secho(f"role '{role}' not found", fg="red", err=True)
        raise typer.Exit(1) from exc
    used = [p.name for p in Catalog.used_by(a, store.list_agents())]
    if len(used) > 1:
        typer.secho(f"Warning: shared by {', '.join(used)}.", fg="yellow")
    subprocess.run([os.environ.get("EDITOR", "vi"), str(a.path)], check=False)


# ---------------------------------------------------------------- chat and administration
@app.command()
def chat(
    agent: Annotated[str | None, typer.Argument(help="Name or UUID of the agent.")] = None,
    admin: Annotated[bool, typer.Option("--admin", help="Opens Claude Code with the admin MCP.")] = False,
    port: Annotated[int | None, typer.Option()] = None,
    factory: FactoryOption = None,
) -> None:
    """Chats with an agent of the running factory, or (--admin) manages the factory by conversation."""
    base = _url_base(port)
    if admin:
        config = {"mcpServers": {"dark-factory-admin": {"type": "http", "url": f"{base}/admin/{token_admin()}"}}}
        instruction = (
            "You are administering Dark Factory. Use the dark-factory-admin MCP tools to list, create and edit "
            "factories, agents and roles, and to submit requests. Confirm changes with the user."
        )
        os.execvp("claude", ["claude", "--mcp-config", json.dumps(config), "--append-system-prompt", instruction])
    if not agent:
        typer.secho("give an agent or use --admin", fg="red", err=True)
        raise typer.Exit(1)
    uuid_p = _agent_uuid(_factory(factory), agent)
    with httpx.Client(base_url=base, timeout=10) as c:
        seen_items = len(c.get(f"/api/agents/{uuid_p}/chat").json())
        typer.echo("Ctrl+C to quit.")
        while True:
            text = typer.prompt("you")
            c.post(f"/api/agents/{uuid_p}/chat", json={"text": text})
            limit = time.monotonic() + 600
            while time.monotonic() < limit:
                time.sleep(1)
                conversation = c.get(f"/api/agents/{uuid_p}/chat").json()
                for m in conversation[seen_items:]:
                    if m["role"] != "entry":
                        typer.echo(f"{'→' if m['role'] == 'tool' else agent}: {m['text']}")
                seen_items = len(conversation)
                if (
                    c.get(f"/api/agents/{uuid_p}").json()["state"].get("status") in ("idle", "awaiting_orders")
                    and conversation
                ):
                    break


@app.command()
def connect(
    tool: Annotated[str, typer.Argument(help="claude or cursor.")],
    project: Annotated[
        Path | None, typer.Option(help="Installs skills and commands only in this project, instead of for your user.")
    ] = None,
    port: Annotated[int | None, typer.Option(help="Port of the serve (default: the registry's).")] = None,
    no_mcp: Annotated[bool, typer.Option("--no-mcp", help="Does not register the admin MCP.")] = False,
) -> None:
    """Installs the skills and the /df-* commands in Claude Code or Cursor and registers the admin MCP."""
    from dark_factory.admin.connect import TOOLS, install_files, register_mcp_claude, register_mcp_cursor

    if tool not in TOOLS:
        typer.secho("use: dark-factory connect claude | cursor", fg="red", err=True)
        raise typer.Exit(1)
    target = TOOLS[tool]
    destination = (project.resolve() if project else Path.home()) / target.user_folder
    installed = install_files(tool, destination)
    typer.echo(f"{len(installed)} skills and commands installed in {destination}")
    if not no_mcp:
        url = f"{_url_base(port)}/admin/{token_admin()}"
        if tool == "cursor":
            register_mcp_cursor(Path.home() / ".cursor" / "mcp.json", url)
            typer.echo("MCP dark-factory-admin registered in ~/.cursor/mcp.json")
        elif shutil.which("claude") and register_mcp_claude(url):
            typer.echo("MCP dark-factory-admin registered in Claude Code (user scope)")
        else:
            typer.secho("Could not register the MCP; run the command from `dark-factory admin-token`.", fg="yellow")
    typer.echo(f"Restart {target.name}. Try /df-status with the factory running (dark-factory serve).")


@app.command("admin-token")
def admin_token(
    new_one: Annotated[
        bool, typer.Option("--new", help="Generates a new token (invalidates the previous one).")
    ] = False,
    port: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Shows how to register the admin MCP in your Claude Code."""
    token = token_admin(new_one)
    typer.echo(f"Token in {admin_token_path()} (permission 0600).")
    typer.echo(f"claude mcp add --transport http dark-factory-admin {_url_base(port)}/admin/{token}")
