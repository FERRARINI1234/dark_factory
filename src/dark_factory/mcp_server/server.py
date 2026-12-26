from __future__ import annotations

import asyncio
import secrets
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from dark_factory.domain.models import Agent
from dark_factory.mcp_server.tools import FactoryTools, Refusal

TOKEN_HEADER = "x-dark-factory-token"
Scope = MutableMapping[str, Any]
ASGIApp = Callable[[Scope, Callable[[], Awaitable[Any]], Callable[[Any], Awaitable[None]]], Awaitable[None]]


class Tokens:
    """One token per agent session; the token in the URL identifies the caller."""

    def __init__(self) -> None:
        self._by_token: dict[str, str] = {}

    def emit(self, agent_uuid: str) -> str:
        self.revoke_from_agent(agent_uuid)
        token = secrets.token_urlsafe(24)
        self._by_token[token] = agent_uuid
        return token

    def revoke_from_agent(self, agent_uuid: str) -> None:
        for token in [t for t, p in self._by_token.items() if p == agent_uuid]:
            del self._by_token[token]

    def agent(self, token: str | None) -> str | None:
        return self._by_token.get(token or "")


class TokenInUrl:
    """Rewrites /mcp/<token>/... to /mcp and passes the token in a server-controlled header."""

    def __init__(self, app: ASGIApp, prefix: str = "/mcp") -> None:
        self.app = app
        self.prefix = prefix

    async def __call__(
        self, scope: Scope, receive: Callable[[], Awaitable[Any]], send: Callable[[Any], Awaitable[None]]
    ) -> None:
        if scope["type"] == "http" and scope["path"].startswith(self.prefix + "/"):
            rest = scope["path"][len(self.prefix) + 1 :]
            token = rest.split("/", 1)[0]
            headers = [(k, v) for k, v in scope["headers"] if k.decode().lower() != TOKEN_HEADER]
            headers.append((TOKEN_HEADER.encode(), token.encode()))
            scope = {**scope, "path": self.prefix, "raw_path": self.prefix.encode(), "headers": headers}
        await self.app(scope, receive, send)


def create_mcp_server(tools: FactoryTools, tokens: Tokens) -> MCPServer:
    mcp = MCPServer(
        "dark-factory",
        instructions="Factory tools: team, specs, tasks, messages, integration, memory, knowledge and PR.",
    )

    def who(ctx: Context) -> Agent:
        agent_uuid = tokens.agent((ctx.headers or {}).get(TOKEN_HEADER))
        if not agent_uuid:
            raise Refusal("Unknown or closed session.")
        return tools.store.get_agent(agent_uuid)

    f = tools

    @mcp.tool()
    def get_my_team(ctx: Context) -> str:
        """Your manager, your direct reports and your peers."""
        return f.get_my_team(who(ctx))

    @mcp.tool()
    def get_spec(spec_id: str, ctx: Context) -> str:
        """A spec's goal, definition of done and tasks."""
        return f.get_spec(who(ctx), spec_id)

    @mcp.tool()
    def get_task(spec_id: str, task_id: str, ctx: Context) -> str:
        """A task's details and history."""
        return f.get_task(who(ctx), spec_id, task_id)

    @mcp.tool()
    def create_spec(
        title: str, request: str, goal: str, definition_of_done: str, ctx: Context, issue: str | None = None
    ) -> str:
        """Opens a spec (1 spec = 1 PR) from a request. If the request came from an issue, pass its number in
        `issue`: the spec's PR closes the issue."""
        return f.create_spec(who(ctx), title, request, goal, definition_of_done, issue)

    @mcp.tool()
    def create_task(
        spec_id: str,
        title: str,
        description: str,
        definition_of_done: str,
        ctx: Context,
        assignee: str | None = None,
        depends_on: list[str] | None = None,
    ) -> str:
        """Creates a task (1 task = 1 commit) in the spec; `assignee` is a name or UUID."""
        return f.create_task(who(ctx), spec_id, title, description, definition_of_done, assignee, depends_on)

    @mcp.tool()
    def assign_task(
        recipient: str, text: str, ctx: Context, spec_id: str | None = None, task_id: str | None = None
    ) -> str:
        """Assigns work to a direct report (and makes them the task's assignee, if a task is given)."""
        return f.assign_task(who(ctx), recipient, text, spec_id, task_id)

    @mcp.tool()
    def send_message(recipient: str, text: str, ctx: Context, urgent: bool = False) -> str:
        """Message to your manager, a direct report or a peer. `urgent` interrupts the recipient's turn."""
        return f.send_message(who(ctx), recipient, text, urgent)

    @mcp.tool()
    async def start_task(spec_id: str, task_id: str, ctx: Context, existing_work: str | None = None) -> str:
        """Moves your task to doing and prepares your worktree from the current integration. Call it BEFORE editing.
        If the worktree has work that was not integrated, the call is refused and lists it; call again with
        existing_work='keep' (use that work) or 'discard' (start over from the integration)."""
        return await f.start_task(who(ctx), spec_id, task_id, existing_work)

    @mcp.tool()
    async def report_done(spec_id: str, task_id: str, summary: str, ctx: Context) -> str:
        """Tells your manager the task is ready for review and integration."""
        return await f.report_done(who(ctx), spec_id, task_id, summary)

    @mcp.tool()
    async def task_diff(spec_id: str, task_id: str, ctx: Context) -> str:
        """Reviewer or assignee: what the assignee's branch adds to the spec branch (stat and patch). Use it to review
        before integrate_task or return_task."""
        return await f.task_diff(who(ctx), spec_id, task_id)

    @mcp.tool()
    def return_task(spec_id: str, task_id: str, reason: str, ctx: Context) -> str:
        """Reviewer: returns the task to its assignee with the reason."""
        return f.return_task(who(ctx), spec_id, task_id, reason)

    @mcp.tool()
    async def block_task(spec_id: str, task_id: str, reason: str, ctx: Context) -> str:
        """Marks your task as blocked and tells your manager."""
        return await f.block_task(who(ctx), spec_id, task_id, reason)

    @mcp.tool()
    async def unblock_task(spec_id: str, task_id: str, ctx: Context) -> str:
        """Manager: unblocks a report's task."""
        return await f.unblock_task(who(ctx), spec_id, task_id)

    @mcp.tool()
    async def integrate_task(spec_id: str, task_id: str, ctx: Context, without_changes: bool = False) -> str:
        """Reviewer: integrates the task, squashing the assignee's branch into 1 commit on the spec branch. With
        `without_changes`, accepts a task whose work is not in the repository (a knowledge map, an analysis): done
        without a commit, refused if the assignee's worktree has changes."""
        return await f.integrate_task(who(ctx), spec_id, task_id, without_changes)

    @mcp.tool()
    async def finish_integration(spec_id: str, task_id: str, ctx: Context) -> str:
        """After you resolve an integration conflict (git add done), creates the task's commit."""
        return await f.finish_integration(who(ctx), spec_id, task_id)

    @mcp.tool()
    def hire_agent(
        name: str,
        title: str,
        provider: str,
        model: str,
        role: str,
        ctx: Context,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        context_window_max: int = 120_000,
        about: str = "",
    ) -> str:
        """Hires an agent who reports to you (requires permission to hire)."""
        return f.hire_agent(who(ctx), name, title, provider, model, role, skills, mcps, context_window_max, about)

    @mcp.tool()
    def assign_skills(
        recipient: str,
        ctx: Context,
        skills: list[str] | None = None,
        mcps: list[str] | None = None,
        mode: str = "add",
    ) -> str:
        """Manager: gives skills and MCPs to someone below you, as the task needs.
        mode: 'add', 'remove' or 'replace'. MCPs come from the factory catalog (see get_my_team)."""
        return f.assign_skills(who(ctx), recipient, skills, mcps, mode)

    @mcp.tool()
    async def finish_sync(spec_id: str, ctx: Context) -> str:
        """After you resolve the conflicts of the sync with the base branch (git add in the integration worktree),
        continues the rebase. Only for the system sync task."""
        return await f.finish_sync(who(ctx), spec_id)

    @mcp.tool()
    def save_learning(text: str, ctx: Context, general: bool = False, section: str = "learnings") -> str:
        """Writes a line to your personal memory. section: project (about the project), preferences (the owner's),
        learnings or errors (mistakes to avoid). general=true also promotes it to the knowledge base."""
        return f.save_learning(who(ctx), text, general, section)

    @mcp.tool()
    def rewrite_memory(text: str, ctx: Context) -> str:
        """Replaces your memory with a consolidated version: merge duplicates, drop what no longer holds and keep the
        sections About the project, Owner preferences, Learnings and Mistakes to avoid. Anything that holds for the
        whole team goes to the knowledge base first (knowledge_save)."""
        return f.rewrite_memory(who(ctx), text)

    @mcp.tool()
    async def dismiss_agent(agent: str, reason: str, ctx: Context) -> str:
        """Manager: dismisses someone below you who has no task (awaiting orders). The agent is disabled; their
        memory and files stay. Refused for anyone with an open task, the Supervisor, the reviewer and QA."""
        return await f.dismiss_agent(who(ctx), agent, reason)

    @mcp.tool()
    def set_personality(agent: str, personality: str, ctx: Context) -> str:
        """Manager: sets the tone, values, work style and collaboration of someone below you."""
        return f.set_personality(who(ctx), agent, personality)

    @mcp.tool()
    def write_note(title: str, text: str, ctx: Context, spec_id: str | None = None) -> str:
        """Creates a free-form note in the knowledge base (knowledge/notes). For a rule, pattern or component, use
        knowledge_save."""
        return f.write_note(who(ctx), title, text, spec_id)

    @mcp.tool()
    def write_adr(title: str, context: str, decision: str, consequences: str, ctx: Context) -> str:
        """Records a technical decision (ADR) in the knowledge base, under architecture/decisions."""
        return f.write_adr(who(ctx), title, context, decision, consequences)

    # ---------- knowledge ----------
    @mcp.tool()
    def knowledge_search(question: str, ctx: Context, kind: str | None = None, region: str | None = None) -> str:
        """Searches the project knowledge base (business, architecture, patterns, operations, code, history,
        external knowledge and repository docs). kind: rule, entity, component, pattern...; region: business, kb:,
        repo..."""
        who(ctx)
        return f.knowledge.search(question, kind, region)

    @mcp.tool()
    def knowledge_read(node: str, ctx: Context) -> str:
        """Reads a whole knowledge node, with its outgoing and incoming relations."""
        who(ctx)
        return f.knowledge.read(node)

    @mcp.tool()
    def knowledge_neighbors(node: str, ctx: Context, relation: str | None = None, depth: int = 1) -> str:
        """What is linked to a node (up to 3 hops), optionally only through one relation type."""
        who(ctx)
        return f.knowledge.show_neighbors(node, relation, depth)

    @mcp.tool()
    def knowledge_path(source: str, target: str, ctx: Context) -> str:
        """How two nodes are linked: the shortest path in the graph (e.g. from a rule to a module)."""
        who(ctx)
        return f.knowledge.show_path(source, target)

    @mcp.tool()
    def knowledge_context(topic: str, ctx: Context) -> str:
        """A ready-made package on a topic: the most relevant nodes and their neighbors. Use it BEFORE starting a
        task."""
        who(ctx)
        return f.knowledge.build_context(topic)

    @mcp.tool()
    def knowledge_save(
        kind: str,
        title: str,
        description: str,
        ctx: Context,
        body: str = "",
        relations: list[str] | None = None,
        sources: list[str] | None = None,
        tags: list[str] | None = None,
        confidence: str = "verified",
        node: str | None = None,
    ) -> str:
        """Creates or updates a knowledge note in the right place of the taxonomy. relations: ["applies_to
        business/entities/order", ...]. sources: where it came from (repo:path#L10, spec:SPEC-1). Search first so
        you do not duplicate; one idea per note; confidence: verified | inferred | unconfirmed."""
        return f.knowledge.register(
            who(ctx).name,
            kind,
            title,
            description,
            body,
            relations or [],
            sources or [],
            tags or [],
            confidence,
            node,
        )

    @mcp.tool()
    def knowledge_gaps(ctx: Context) -> str:
        """Knowledge base health: errors (broken links, vocabulary), contradictions, notes whose source changed, notes
        to confirm, orphans and notes without a description. It is the curation work list."""
        who(ctx)
        return f.knowledge.gaps()

    @mcp.tool()
    async def knowledge_map_code(ctx: Context) -> str:
        """Builds or updates the code/ region of the knowledge base from Graphify (if installed): one note per module
        with what it defines and what it depends on. Without Graphify, explains how to do it with the skill."""
        author = who(ctx).name
        return await asyncio.to_thread(f.knowledge.map_code, author)

    @mcp.tool()
    def knowledge_link(source: str, relation: str, target: str, ctx: Context) -> str:
        """Adds a typed relation between two existing nodes (the source must be in the knowledge base)."""
        return f.knowledge.link(who(ctx).name, source, relation, target)

    @mcp.tool()
    def save_handoff(text: str, ctx: Context) -> str:
        """Summary for your next session, when your context is renewed."""
        return f.save_handoff(who(ctx), text)

    @mcp.tool()
    async def review_pr(spec_id: str, decision: str, comments: str, ctx: Context) -> str:
        """Reviewer: decision = 'approve' or 'request_changes'."""
        return await f.review_pr(who(ctx), spec_id, decision, comments)

    @mcp.tool()
    async def qa_approve(spec_id: str, ctx: Context, remark: str = "") -> str:
        """QA: the spec in QA meets its definition of done; the PR is opened."""
        return await f.qa_approve(who(ctx), spec_id, remark)

    @mcp.tool()
    async def qa_reject(spec_id: str, reasons: list[str], ctx: Context) -> str:
        """QA: rejects the spec in QA. One reason per problem; each becomes a fix task."""
        return await f.qa_reject(who(ctx), spec_id, reasons)

    return mcp


def app_mcp(mcp: MCPServer, prefix: str = "/mcp") -> tuple[Starlette, TokenInUrl]:
    """The MCP Starlette app and the wrapper that takes the token from the URL. The lifespan of whoever mounts it
    must enter `mcp.session_manager.run()`."""
    safety = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    )
    app = mcp.streamable_http_app(streamable_http_path=prefix, transport_security=safety)
    return app, TokenInUrl(app, prefix)
