<div align="center">

<img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/banner.png" alt="Dark Factory: a local factory of AI agents that work like a real team" width="100%">

You describe what you need. A Supervisor writes the spec, breaks it into tasks, hires specialists,
delegates, reviews and integrates. A Reviewer approves the PR and the merge lands on `main`.
It works with **Claude Code**, **Cursor**, **OpenCode** and **Antigravity**. Each agent works in its own worktree, and **git is the source of truth**.

The product (CLI, UI, prompts, skills) is in English; the agents write their work in the factory's
[language](#language).

![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)
![MIT License](https://img.shields.io/badge/license-MIT-green)
[![PyPI](https://img.shields.io/pypi/v/dark-factory-cli?color=5ec3f2)](https://pypi.org/project/dark-factory-cli/)
![Providers](https://img.shields.io/badge/providers-Claude%20Code%20%7C%20Cursor%20%7C%20OpenCode%20%7C%20Antigravity-8A2BE2)
![Status](https://img.shields.io/badge/status-alpha-orange)
[![CI](https://github.com/FERRARINI1234/dark_factory/actions/workflows/ci.yml/badge.svg)](https://github.com/FERRARINI1234/dark_factory/actions/workflows/ci.yml)

</div>

---

## Contents

- [Why it exists](#why-it-exists)
- [Features](#features)
- [How it works](#how-it-works)
- [Installation](#installation)
- [Getting started](#getting-started)
- [Language](#language)
- [Requests: where work comes in](#requests-where-work-comes-in)
- [Agents and roles](#agents-and-roles)
- [The browser interface](#the-browser-interface)
- [Project knowledge](#project-knowledge)
- [Agent tools (factory MCP)](#agent-tools-factory-mcp)
- [Manage from your Claude Code or Cursor](#manage-from-your-claude-code-or-cursor)
- [Manage by conversation (admin MCP)](#manage-by-conversation-admin-mcp)
- [Factory configuration](#factory-configuration)
- [Layout of a factory](#layout-of-a-factory)
- [Providers and PR hosts](#providers-and-pr-hosts)
- [Security](#security)
- [Known limitations](#known-limitations)
- [Upgrading from 0.6](#upgrading-from-06)
- [Development](#development)
- [License](#license)

---

## Why it exists

A single agent solves tasks. Real work needs **organization**: someone who understands the request,
splits the work, picks who does what, follows up, reviews and only lets in what is ready.

Dark Factory builds that organization out of AI agents:

- **A real hierarchy.** Manager, Supervisor, developers, QA, Reviewer. Each manager instructs and
  steps into the sessions of their reports, and nobody talks outside their own line.
- **Engineering discipline.** 1 task = 1 commit. 1 spec = 1 PR. The merge only happens with the
  Reviewer's approval.
- **Memory that stays.** Each agent has a UUID (its "ID number") and `.md` files with who it is, what it
  has done and what it has learned, and it carries that into the next specs.
- **No database.** All state lives in Markdown, in the factory's own git: you can read,
  edit, audit and version it.
- **Autonomous, but under control.** Pause, stop and a budget in dollars.
- **Checked by something that is not an LLM.** Deterministic checks (your test suite) run before each
  integration and before the merge; what does not pass does not get in.

<p align="center"><img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/hierarchy.png" alt="Any hierarchy, any provider: a manager over two supervisors, each with developers on Claude Code, Antigravity, Cursor and OpenCode, plus QA, PR reviewer and librarian" width="100%"></p>

## Features

| | |
|---|---|
| **Agent hierarchy** | Any depth (Manager → PO → Supervisor → Devs → QA). The manager delegates, follows up, sends work back and steps in. |
| **Multi-provider** | Claude Code, Cursor, OpenCode and Antigravity in the same factory, each agent with its own model (e.g. Opus for the Supervisor, Haiku for the devs, Composer in Cursor, Gemini in Antigravity). |
| **Autonomous hiring** | With "can hire" turned on, an agent hires reports as the request requires, up to a limit per manager. |
| **Skills and MCPs assigned by the manager** | A manager grants or removes skills and MCPs for their reports, from a factory catalog. |
| **One worktree per agent** | Each agent works in isolation; the manager integrates with a squash. |
| **Full spec flow** | Request → spec → tasks → execution → integration → PR → review → merge → cleanup. |
| **Reviewer agent** | Reviews the diff, runs the tests, approves or requests changes, which become new tasks. |
| **Context control** | Maximum window per agent. When it reaches the limit (80% by default), the agent writes a handoff and the session is renewed without losing the thread. |
| **Memory in `.md`** | `AGENT.md`, `MEMORY.md` (learnings) and `TASKS.md` (history) for each agent. |
| **Project knowledge** | A graph of Markdown notes on business, architecture, patterns, operations, code and history, plus external knowledge bases and the target repository's documentation. Agents query it and write to it through tools; the map goes into every agent's prompt. |
| **Browser UI** | Live hierarchy with each agent's current task, time, tokens, cost and context, a board of the tasks and chat with any agent. |
| **Several request channels** | UI, terminal, file, chat with the Supervisor and your own Claude Code via MCP. |
| **Manage from the UI, the terminal or by conversation** | Hire, edit and disable agents and roles in the browser, in the CLI or from your Claude Code or Cursor, with ready-made `/df-*` skills and commands (`dark-factory connect`). |
| **Brakes** | Pause and resume at any time; the budget pauses the factory on its own. |
| **Deterministic checks** | A command of yours (e.g. `uv run pytest -q`) runs with the squash applied, before each task commit, and again before the merge. If it fails, nothing gets in, and the task goes back to the assignee with the output. |
| **Always-current base** | Each spec starts from a freshly fetched base and is rebased onto it before the PR and the merge. A conflict becomes a task for the Supervisor. |
| **Resilience** | Turn watchdog, automatic resume when the provider goes down, a "stuck" agent with a button to resume it, and resumption of open work after the factory restarts. |
| **PR hosts** | GitHub (`gh`), Azure DevOps (`az repos`) or local, with no remote at all. |

## How it works

<p align="center"><img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/how-it-works.png" alt="How a request becomes a merged pull request: request, spec and tasks, delegate, review and integrate, QA and PR, merge" width="100%"></p>

**A single orchestrator** (FastAPI + uvicorn on `127.0.0.1`) is the only process that writes to the factory's
files. Agents do not edit the state directly: they act only through the tools of the **factory MCP**,
which validates hierarchy, permissions and transitions. The LLM decides; the orchestrator executes.

The life cycle of a spec, in the tools the agents call: the Supervisor runs `create_spec` and `create_task`, then
`assign_task`; the developer runs `start_task` (in its own worktree), commits and calls `report_done`; the
Supervisor reads it with `task_diff` and calls `integrate_task` (one squashed commit, `T-01: ...`). With every task
integrated, the PR opens, the Reviewer calls `review_pr`, and the factory merges into `main` and removes the
worktrees and branches.

If the Reviewer requests changes, the spec goes back to `in_progress`, the Supervisor creates new tasks and the cycle
repeats until approval.

**What the orchestrator guarantees on its own**, without relying on the LLM:

- **Integration checks.** With `checks` configured, `integrate_task` applies the squash, runs the command in the
  integration worktree and only then commits. If it fails, it undoes the squash and returns the task to the assignee with
  the last lines of the output and the path to the log (`.runtime/checks/`).
- **Sync with the base.** When the last task is integrated, the factory fetches the base and rebases the
  spec branch. On a conflict, the rebase stays stopped and the Supervisor gets the system task
  "Sync with the base", which ends with `finish_sync`. The same check runs before the merge
  if the base moved during the review.
- **Merge checks.** After the sync, the checks run again. If they fail, the spec goes back to `in_progress`
  with the task "Fix the merge checks failure".
- **Owner approval.** With `approval: auto` (the default), the factory merges whatever the Reviewer approves,
  with nobody involved. With `owner`, the approved spec stays `awaiting_owner` until you decide with the card's buttons, with
  `dark-factory approve SPEC-003 [--reject "reason"]` or with `admin_approve_spec`; each rejection
  reason becomes a task. With `host`, the PR stays open and the merge is yours on GitHub or Azure DevOps; the
  factory checks every 2 minutes and, once merged, does the cleanup and the history note (closed without a merge, it archives the spec).
- **Per-spec budget (optional).** With `budget_per_spec_usd`, a spec whose spending (the turns of whoever works on
  its tasks) reaches the budget is blocked: its messages are kept and nobody is woken up by them, and
  whoever was in a turn finishes that turn. The other specs carry on. The owner raises it with
  `dark-factory spec raise-budget SPEC-003 --amount 5`, with the button on the card or with `admin_raise_budget`.
- **QA (optional).** After the merge checks and before the PR. With only `qa_command`, it is one more check: if
  it fails, it becomes the task "Fix the QA command failure". With a `qa` agent, the spec goes to `in_qa`, and
  the agent gets the integration worktree and the command output. It decides with `qa_approve` (the PR opens) or
  `qa_reject(reasons)`: each reason becomes a fix task and, once those are integrated, the spec goes back to QA.
- **Sessions that do not vanish.** A turn longer than `turn_timeout_s` gets a status request; with no answer,
  the agent becomes **stuck**, its manager is notified and the slot is freed. If the provider process dies, the
  session is resumed with the same `session_id`, with increasing waits, up to 3 times. When the factory restarts, anyone
  who had open work resumes their own session with the list of pending items.

## Installation

**Requirements**

- Linux (including WSL) or macOS
- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- git
- [Claude Code](https://code.claude.com), authenticated (`claude`)
- Optional:
  - [Cursor CLI](https://cursor.com/cli) (`agent`, already logged in with `agent login`) for agents on Cursor
  - [OpenCode](https://opencode.ai) (`opencode`, with the LLM provider's credentials configured) for agents
    on OpenCode
  - [Antigravity CLI](https://antigravity.google) (`agy`, signed in once by running `agy`) for agents on
    Antigravity (Gemini models); at the `rules` and `sandbox` levels it needs the system sandbox (bubblewrap on
    Linux)
  - `gh`, authenticated, for PRs on GitHub
  - `az` with the `azure-devops` extension for PRs on Azure DevOps

**Install**

From PyPI (from 0.5.0 on) or straight from GitHub:

```bash
uv tool install dark-factory-cli                                          # PyPI (the command is dark-factory)
uv tool install git+https://github.com/FERRARINI1234/dark_factory.git     # GitHub, the main branch
```

Or from a clone:

```bash
git clone https://github.com/FERRARINI1234/dark_factory.git
cd dark_factory
uv tool install .        # installs the dark-factory command
dark-factory init        # prepares ~/.dark_factory
dark-factory doctor      # checks git, claude, cursor, opencode, agy, gh and az
dark-factory check-providers   # a minimal real turn on each CLI: checks the stream (a few cents)
dark-factory connect claude    # optional: skills, /df-* commands and MCP in your Claude Code (or: cursor)
```

If you would rather not install it, run `uv sync` and use `uv run dark-factory ...`.

## Getting started

**The shortest path** is `quickstart`, which asks for the minimum (repository, name, team template, test
command, budget, isolation, language) and detects the test command from the repository's language:

```bash
dark-factory quickstart                         # interactive; --yes accepts every default
dark-factory quickstart --repo git@github.com:you/your-app.git --team feature --budget 20 --yes
```

From the IDE, `/df-start` runs the same conversation in the Claude Code or Cursor chat and creates the factory without you
opening the terminal (it uses `dark-factory quickstart --detect --json` and the non-interactive mode).

The manual step-by-step, for those who want to control every option:

**1. Create a factory pointing at the repository the agents will work on**

```bash
dark-factory factory new ~/factories/alfa \
  --name Alfa \
  --repo git@github.com:you/your-app.git \
  --catalog claude:~/.claude/agents \
  --checks "uv run pytest -q" \
  --budget 20
```

This creates the factory folder with its own git, a bare clone of the target and two ready-made agents:

- **Supervisor** (Claude Opus), which can hire reports;
- **Reviewer** (Claude Sonnet), the PR reviewer.

`--catalog` points to folders of roles you already have (for example, your Claude Code agents) to
serve as a base for the agents. `--checks` is the command that must pass before each integration and each
merge (use the target's test suite). `--budget` pauses the factory when it reaches US$ 20. `--language` sets the
[language](#language) the agents write in.

**Team templates.** `--team` replaces the two agents with a ready-made team, with hierarchy, titles and
generic roles (MIT) copied into `roles/`. `dark-factory factory teams` lists the available ones:

| Template | Team |
|---|---|
| `feature` | Supervisor, Reviewer, two devs, QA and Librarian |
| `bugfix` | Supervisor, Reviewer, one dev and a QA who reproduces the bug |
| `refactor` | Supervisor, demanding Reviewer, two devs and Librarian |

In a factory that already exists, `admin_apply_team` (admin MCP) hires the template's agents and
fills the empty slots; whoever is already Supervisor or Reviewer stays.

**2. Start the factory**

```bash
dark-factory serve --factory ~/factories/alfa
# Dark Factory · Alfa → http://127.0.0.1:7800
dark-factory stop --factory ~/factories/alfa    # stops the serve and ends the agents' sessions
```

`dark-factory status` shows the overview in the terminal (team, open specs, stuck agents and waiting
requests), even when the factory is down; `--spec SPEC-001 --timeline` shows the spec's tasks and timeline.
`dark-factory board` shows the task board of all open specs (to do, in progress, blocked, done), with the time
each task has been in its column and what is stalled; `--in-progress` keeps only the tasks in progress.
`dark-factory spec history SPEC-001` shows everything that happened in a spec, open or merged: its numbers, its
stages, the trace from the spec to each task's commit, each task and the commits, including the replaced ones
(an attempt sent back, a commit rewritten by a rebase on the base branch).
`dark-factory report --period 30d` prints the delivery report of the period in Markdown (`--csv` for one line
per delivered spec, `--json` for the API shape): specs delivered (by merge date) and opened, pull requests opened,
merged and closed without merge, approval on the first review, median time from request to merge, cost, where the
time of the specs goes and the table of delivered specs.
`dark-factory metrics --since 7d` shows, per agent, model and
provider, the completed tasks, the tasks sent back, the approval rate of reviewers, the cost and time per
task and the tokens.

**Shutting down loses nothing.** Specs, tasks, agents, memories, ADRs and notes are `.md` files committed to the factory's
git, and the code lives in the worktrees and in the target repository. On the next start, anyone who had open
work resumes their own session with the list of what was pending. The only thing lost is the reply the provider
was writing at the moment of shutdown.

A factory runs one `serve` at a time: a second one is refused. If `serve` dies without closing the sessions
(`kill -9`, machine crash), the next start, or `stop`, closes the leftover ones.

**3. Ask for something**

```bash
dark-factory request "Export the trace as JSON" \
  --text "A /trace.json endpoint that returns the run's spans, with a test."
```

Open `http://127.0.0.1:7800` and follow along: the Supervisor creates the spec, hires whoever it needs, delegates and
integrates, and the PR is reviewed and merged.

> **Tip:** to spend less while experimenting, switch the models:
> `dark-factory agent edit Supervisor --model claude-sonnet-5-6` and
> `dark-factory agent edit Reviewer --model claude-haiku-5-5`.

## Language

Each factory has a `language` field in `FACTORY.md` (for example `en` or `pt-BR`). The agents write specs, tasks,
commit messages, pull request titles and descriptions, knowledge notes and their messages in it. The product
itself, and the instructions the system sends to the agents, stay in English.

A new factory takes the language from the system locale (`pt_BR.UTF-8` becomes `pt-BR`; no locale means `en`).
Choose another with `dark-factory quickstart --language es` or `dark-factory factory new ... --language es`, or
edit the field and commit.

## Requests: where work comes in

| Channel | How |
|---|---|
| **UI** | **New request** button |
| **Terminal** | `dark-factory request "what you need"`, with `--text "..."` or `--file request.md` if you want to separate title and description; priority with `--priority high` (`low`, `normal` or `high`) |
| **File** | Drop a `.md` into the factory's `requests/inbox/` |
| **Chat** | Talk to the Supervisor through the UI or with `dark-factory chat Supervisor` |
| **Your Claude Code** | The `submit_request` tool of the admin MCP |

The running factory picks up new requests, hands them to the Supervisor and moves them to `requests/accepted/`.

**Which factory.** Without `-f`, `dark-factory request` picks in this order: the factory named in the text ("in
Beta, fix the login"), the one in the current folder (the target repository or the factory folder) and the only registered one. When
in doubt, it lists the options and asks. `/df-request` follows the same order and asks in the chat.

**New project.** For something that does not exist yet, the factory is created along with it:

```bash
dark-factory request "Build a shop with a product catalog" --new-project Shop       # local repository
dark-factory request "..." --new-project Shop --host github                          # or on GitHub
dark-factory request "..." --new-project Shop --host azure --azure my-org/my-project # or on Azure DevOps
```

The command creates the repository (README, `.gitignore` and the initial commit; by default in
`~/projects/<name>`, or `--project-folder`), the factory with the `quickstart` defaults (`--team` picks the team) and
submits the request. Then just start it with `dark-factory serve`.

**Issue, when there is one.** A reference in the text (`#12`, the URL of a GitHub issue or of an Azure
DevOps work item) is read by `gh` or `az`: title and body go into the request, with the link. The spec's PR carries
`Closes #12` (GitHub) or the link to the work item (Azure DevOps), and the factory comments on the issue when it opens the PR.

## Agents and roles

An **agent** is a role with an identity:

```
agent = role (.md) + name + title + provider/model + skills + MCPs + manager + memory
```

The **role** is a `.md` with the instructions for the job, like Claude Code agents. It can come:

- from the factory's `roles/`;
- from an external catalog (`--catalog`);
- from a direct path to a `.md`.

The same role can serve several agents. The UI warns you when you edit a shared role and
offers to duplicate it just for that agent.

**From the terminal**

```bash
dark-factory agent list
dark-factory agent hire Diego \
  --title "Data Engineer" \
  --role python-developer \
  --manager Supervisor \
  --provider claude --model claude-haiku-5-5 \
  --skill python --skill design-patterns \
  --mcp context7 \
  --context 120000
dark-factory agent edit Diego --context 80000 --can-hire
dark-factory agent edit Diego --personality "Tone: direct. Values: tests before code."
dark-factory agent disable Diego          # memory and files stay
dark-factory agent resume Diego           # unsticks a stuck agent

dark-factory role list                    # roles and which agents use each one
dark-factory role show python-developer
dark-factory role edit python-developer   # opens it in $EDITOR
```

To hire an agent on Cursor, just change the provider:

```bash
dark-factory agent hire Caio --title "Python Developer" --role python-developer \
  --manager Supervisor --provider cursor --model composer-2.5
```

**Through the hierarchy itself:** an agent with "can hire" hires reports with `hire_agent`, and the manager
adjusts the team's skills with `assign_skills`.

**Awaiting orders.** An agent with no open task is in the "awaiting orders" state: it does not look for work
or explore the machine, it only answers what it is asked. After `idle_max_hours`, its manager is notified
once and can assign a task or dismiss it with `dismiss_agent`. Dismissal disables the agent,
like `agent disable`, and keeps its memory and files. The Supervisor, the Reviewer and QA do not count
toward this.

**Personality and memory.** `AGENT.md` can have a `## Personality` section (tone, values, work
style, collaboration), editable in the UI, with `dark-factory agent edit Diego --personality "..."` or by the
manager, with `set_personality`. `MEMORY.md` is the personal memory, in four sections: About the project,
Owner preferences, Learnings and Mistakes to avoid. When it goes over `memory_max_lines` (200), the
agent consolidates it in the handoff: what applies to everyone moves up to the knowledge base and the memory is
rewritten, trimmed.

## The browser interface

**Several factories.** `dark-factory dashboard` opens at http://127.0.0.1:7799 a light, read-only dashboard with all
the factories on this machine: status, open specs, what is waiting for the owner, stuck agents and the spending of each
one, with the summed total and a link to the UI of each running factory. In the terminal, `dark-factory status --factories`
shows the same as text (and it is what `status` without `-f` shows when there is more than one factory).

The address is `http://127.0.0.1:7800`, served by `dark-factory serve` itself. The screenshots below come from a real
run: three requests to a small to-do CLI, with developers on Claude Code and Antigravity.

**Runs**: the live hierarchy, with each agent's task, context window, cost and model (a live trace of what each one does sits beside it).

<img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/ui-runs.png" alt="Runs view: live hierarchy of agents with their tasks, context usage, cost and provider, and the live trace" width="100%">

**Board**: every task of every open spec, live.

<img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/ui-board.png" alt="Board view: tasks in To do, In progress, Blocked and Done columns" width="100%">

<table>
<tr>
<td width="50%"><b>Spec history</b>: the trace from spec to commits, the numbers and the path, including a QA rejection and a review that asked for changes.<br><br><img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/ui-spec-history.png" alt="Spec history: trace, numbers, spec path and tasks over time"></td>
<td width="50%"><b>Report</b>: what the factory delivered in the period, with the change against the previous one.<br><br><img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/ui-report.png" alt="Delivery report: specs delivered, PRs, approval on first review, request to merge time, cost"></td>
</tr>
<tr>
<td colspan="2"><b>Chat</b>: talk to any agent; your message enters its session as an intervention.<br><br><img src="https://raw.githubusercontent.com/FERRARINI1234/dark_factory/main/docs/images/ui-chat.png" alt="Chat with an Antigravity developer: tool calls, its report and the Supervisor's reply" width="100%"></td>
</tr>
</table>


| View | What it shows |
|---|---|
| **Factory** | Overview: total cost and specs in progress. **Pause factory** / **Resume factory** sit at the top of every screen. |
| **Specs** | The tasks (todo, doing, blocked, done) of each spec, with the PR status. **Timeline** opens the panel with each event of the spec (tasks, checks, tasks sent back, QA, PR, review, merge and stalls) and the accumulated cost. **History** opens the spec's page: numbers (tasks, commits with lines added and removed, returns, checks, reviews, duration, cost and the task that spent most), the path from request to merge, the **Trace** (the spec, its PR and, for each task, the commit that implemented it, with links), each task over time with what happened in it, and all commits under a collapsed section, with a link to each one on GitHub or Azure DevOps. Commits are recorded as they happen, so the history survives the removal of worktrees and branches after the merge |
| **Board** | All tasks of all open specs in four columns (to do, in progress, blocked, done), live. Each card shows the spec, the assignee and provider, the time in the column, running checks and why it is stalled (no activity from the task or its assignee for longer than 4× the turn timeout in progress, where running checks never count as stalled; longer than `idle_max_hours` blocked; or a stuck assignee). Filters by spec and assignee, swimlanes by spec, WIP per agent. Read-only: clicking a card opens its history and a button to chat with the assignee |
| **Runs** | The live hierarchical tree: who is working, on which task, for how long, tokens, cost and context usage |
| **Team** | The hierarchy as a tree, with **Hire agent** and, on each row, **Edit** and **Dismiss**/**Rehire**. The form suggests models based on the provider and offers the skills and MCPs from the factory catalog. Clicking an agent shows its memory (`AGENT.md`, `MEMORY.md`, `TASKS.md`). |
| **Roles** | Roles in `.md`, with editing, duplication and a shared-role warning |
| **Metrics** | Table sortable by agent, model or provider (completed, sent back, reviewer approval, cost and time per task, tokens), with a time window and the cost per task of each model |
| **Report** | How much the factory delivered in 7, 30 or 90 days or all time: specs delivered and opened, pull requests opened, merged and closed, approval on the first review, median request → merge, cost, pull requests per week, where the time of the specs goes (tasks, sync and PR, QA, PR review, waiting for the owner) and the delivered specs, each one linked to its history. Each number shows the change against the previous period of the same length. Exports to CSV and Markdown |
| **Knowledge** | The browsable graph of the knowledge base: search, filter by region, reading a note with clickable relations and the summary of curation gaps |
| **Files** | Browsing of the factory's `.md` files: specs, knowledge, memories |
| **Chat** | Click an agent to open its chat in a new tab; the message goes into its session. A stuck agent shows the **Resume agent** button |

Everything updates in real time over Server-Sent Events.

## Project knowledge

Each factory has a knowledge base in `knowledge/`: Markdown notes with front matter (`kind`, `title`, `description`,
`sources`, `confidence`) and a `## Relations` section with typed links, such as `- applies_to [[business/entities/order]]`.
The folder opens in Obsidian as a graph, with no conversion.

```
knowledge/
├── MAP.md             the project on one page: goes into every agent's prompt
├── business/          glossary, entities/, rules/, metrics/
├── architecture/      components/, integrations/, decisions/ (ADRs)
├── patterns/  operations/  code/  notes/
└── history/           one note per merged spec, linked to what it changed
```

- **Read-only regions** join the same graph: the agents (`agents/`), the factory's external knowledge bases
  (`external_knowledge`, as `kb:<name>/...`) and the target repository's documentation read from the base branch
  (`README`, `CLAUDE.md`, `AGENTS.md`, `docs/`, `adr/`...), as `repo:...`.
- **Relations:** `part_of`, `depends_on`, `uses`, `applies_to`, `implemented_in`, `decided_in`, `replaces`,
  `contradicts`, `tested_by`, `example_of`, `changed_in`, `owned_by`. Other `[[links]]` count as `mentions`.
- **Queries:** BM25 search weighted by centrality, neighbors up to 3 hops, shortest path between two nodes
  and a context pack with a token limit.
- **Life cycle:** on the first request with an empty knowledge base, the Supervisor is instructed to build it; the
  Reviewer checks that a new rule became a note; the merge writes `knowledge/history/<spec>.md` and links to it, with
  `changed_in`, every node whose sources the spec touched. The note lists the commit of each task, the PR and the merge commit.
- **Curation:** the Librarian (built-in role `librarian`, with the `knowledge-curate` and
  `knowledge-map-code` skills) builds and maintains the knowledge base; without her, curation falls to the Supervisor.
- **Graphify (optional):** with [Graphify](https://github.com/graphify-labs/graphify) installed
  (`uv tool install graphifyy`), `dark-factory knowledge map-code` creates one note per module of the target, with
  what it defines and what it depends on. Only the `--code-only` mode is used: local AST, no LLM.

```bash
dark-factory knowledge search "free shipping" --kind rule
dark-factory knowledge show business/rules/free-shipping
dark-factory knowledge neighbors free-shipping --depth 2
dark-factory knowledge path free-shipping code/shop-shipping
dark-factory knowledge lint            # exits with 1 on a broken link or an invalid vocabulary
dark-factory knowledge promote patterns/naming --to ~/kbs/company   # moves the note to a shared knowledge base
```

## Agent tools (factory MCP)

Each session gets the factory MCP with its own token. The tools respect the hierarchy: only the manager
assigns, integrates and sends work back, and only the assignee of the task reports it done.

| Group | Tools |
|---|---|
| Team | `get_my_team`, `send_message`, `hire_agent`, `assign_skills` |
| Specs and tasks | `create_spec`, `get_spec`, `create_task`, `get_task`, `assign_task` |
| Execution | `start_task`, `report_done`, `task_diff` (the reviewer's view of the change), `block_task`, `unblock_task`, `return_task` |
| Git | `integrate_task` (`without_changes=true` for a task with no repository change, such as a knowledge map), `finish_integration` (after resolving a conflict), `finish_sync` (after resolving the conflict with the base) |
| Review | `review_pr`, `qa_approve`, `qa_reject` |
| Knowledge | `knowledge_search`, `knowledge_read`, `knowledge_neighbors`, `knowledge_path`, `knowledge_context`, `knowledge_save`, `knowledge_link`, `knowledge_gaps`, `knowledge_map_code` |
| Memory | `save_learning` (personal memory, by section), `rewrite_memory`, `write_note`, `write_adr` (shortcuts to the knowledge base), `save_handoff` |
| Team (managers) | `set_personality`, `dismiss_agent` |

When a rule blocks an action, the agent gets the reason (for example, "Diego is not your direct report")
and corrects course.

## Manage from your Claude Code or Cursor

The [`integrations/`](https://github.com/FERRARINI1234/dark_factory/tree/main/integrations/) folder has what your Claude Code or Cursor needs to manage the
factory by conversation:

- **4 skills**, in the `SKILL.md` format both clients read:
  - `dark-factory-operate`: overview, board, requests, messaging agents, pausing and resuming;
  - `dark-factory-team`: agents and roles;
  - `dark-factory-setup`: installing, creating a factory, checks, sandbox and budget;
  - `dark-factory-diagnose`: stuck agent, failing checks, conflicts.
- **8 commands:** `/df-start`, `/df-status`, `/df-request`, `/df-team`, `/df-message`, `/df-pause`,
  `/df-resume` and `/df-diagnose`. There is one version per client: with front matter and `$ARGUMENTS` in Claude Code,
  and in plain Markdown in Cursor.

One command installs everything and registers the admin MCP:

```bash
dark-factory connect claude            # skills and commands in ~/.claude, MCP in the user scope
dark-factory connect cursor            # skills and commands in ~/.cursor, MCP in ~/.cursor/mcp.json
dark-factory connect claude --project . --port 7801   # only in this project, factory on another port
```

Restart the client, start the factory (`dark-factory serve`) and try `/df-status`. If the MCP is not
connected or the factory is down, the skills use the CLI (`dark-factory status`, `request`...).

## Manage by conversation (admin MCP)

Manage factories, agents, roles and requests by talking to your Claude Code:

```bash
dark-factory chat --admin       # opens Claude Code already connected to the admin MCP
```

Or register the MCP once and use it in any session:

```bash
dark-factory admin-token        # prints the `claude mcp add --transport http dark-factory-admin ...` command
```

With the MCP registered, just ask for something like: *"hire a QA agent named Lia under the Supervisor, on
Haiku, with the tdd-specialist role"*.

Available tools:

- Factories: `admin_list_factories`, `admin_create_factory` (with `team`), `admin_apply_team`
- Agents: `admin_list_agents`, `admin_hire_agent`, `admin_edit_agent`, `admin_disable_agent`
- Roles: `admin_list_roles`, `admin_get_role`, `admin_edit_role`, `admin_set_role`
- Monitoring: `admin_status`, `admin_board`, `admin_get_spec`, `admin_spec_history`, `admin_metrics`, `admin_report`, `admin_message_agent`
- Operations: `submit_request`, `admin_pause`, `admin_resume`, `admin_resume_agent`, `admin_approve_spec`, `admin_raise_budget`
- Knowledge: `admin_knowledge_search`, `admin_knowledge_read`, `admin_knowledge_context`, `admin_knowledge_gaps`, `admin_knowledge_save`

## Factory configuration

The configuration lives in the front matter of `FACTORY.md`, at the root of the factory:

```yaml
name: Alfa
target_repo: git@github.com:you/your-app.git
base_branch: main
host: auto                 # auto | github | azure_devops | local
language: en               # the language agents write in (see Language)
supervisor: <uuid>
reviewer: <uuid>
role_catalogs:
  - { provider: claude, path: ~/.claude/agents }
compaction_pct: 80         # % of the window that triggers the handoff and the renewal
max_parallel: 6            # sessions working at the same time
budget_usd: 20             # pauses when reached; null = no budget
budget_per_spec_usd: 5     # optional: the spec that reaches it stops alone; the others carry on
prices_usd_per_mtok:       # optional: US$ per million tokens, for models without a built-in price (sample values)
  composer-2.5: { input: 1.25, output: 10, cache: 0.125 }
available_mcps:            # catalog the managers can assign
  context7: { type: http, url: https://mcp.context7.com/mcp }
available_skills: [python, tdd, sql]   # empty = any (the built-in knowledge-* skills always apply)
external_knowledge: [~/kbs/company]    # shared knowledge bases, read as kb:<name>/... (read-only)
memory_max_lines: 200                  # above this, the agent consolidates its memory in the handoff
idle_max_hours: 4                      # no task for this long and the manager is told (null turns it off)
checks:                    # optional, but recommended
  command: uv run pytest -q
  timeout_s: 600
  integration: true        # before each task commit
  merge: true              # after the sync with the base, before the PR and the merge
  env: [DATABASE_URL]      # optional: extra variables the checks receive (the rest stays out)
approval: auto             # auto | owner | host (who decides the merge after the Reviewer)
qa: <uuid>                 # optional: agent that approves or rejects the spec before the PR
qa_command: uv run python -m app --smoke   # optional: smoke test on the integration before the PR
isolation: rules           # none | rules | sandbox (see docs/ISOLATION.md)
sandbox:
  deny: [dark-factory, sudo, git push, git rebase, git worktree]   # shell commands denied to agents
  deny_read: [~/clients]   # extra paths no agent reads (besides ~/.ssh, ~/.aws, .env...)
turn_timeout_s: 1800       # a longer turn gets a status request; twice that with no answer makes the agent stuck
provider_retries: [10, 60, 300]   # wait (s) before each resume when the provider goes down
notifications:             # optional; the URL comes from the environment variable, never from the file
  - {kind: slack, url_env: DF_SLACK_URL}
  - {kind: ntfy, url_env: DF_NTFY_URL, events: [stuck_agent, budget_100, spec_awaiting_owner]}
```

**Notifications.** Destinations `slack`, `discord`, `teams` (Workflows webhook), `ntfy` and `webhook` (generic
JSON). Events: `stuck_agent`, `checks_failed_3x` (same task), `budget_80` and `budget_100` (factory
spending), `spec_budget`, `spec_awaiting_owner`, `pr_open` and `spec_merged`; without `events`, the destination gets
all of them. Sending happens in the background, with a 5 s timeout: a destination that is down only produces a log entry.
`dark-factory notify-test` sends a sample notice to each destination. On the **Factory** screen, **Browser
notifications** turns on the same notices in the browser.

The checks are read from the **committed** version of `FACTORY.md`, so that no agent can swap the command through the shell.
Edit it with the CLI, the admin MCP or by hand followed by a commit; `doctor` warns when there is an uncommitted
change and when there are no checks.

`DARK_FACTORY_HOME` (default `~/.dark_factory`) holds the registry of the factories on this machine and the admin MCP
token.

## Layout of a factory

```
alfa/
├── FACTORY.md                               configuration
├── agents/<uuid>-<name>/
│   ├── AGENT.md                             who it is, title, personality, provider, model, manager, skills
│   ├── MEMORY.md                            personal memory (project, preferences, learnings, mistakes)
│   └── TASKS.md                             history of what it has done
├── roles/                                   roles (.md)
├── specs/spec-001-<title>/
│   ├── SPEC.md
│   └── tasks/{todo,doing,blocked,done}/T-01-<title>.md
├── knowledge/                               the project knowledge (MAP.md, business/, architecture/, ...)
├── requests/{inbox,accepted}/
│
├── repo/                    bare clone of the target repository   ┐
├── worktrees/<agent>/<spec>/  one worktree per agent and spec     │ outside the
└── .runtime/                inboxes, sessions (with the           │ factory's git
                             state.json of each one), traces,      │
                             timeline, checks logs and local PRs   ┘
```

Every state change becomes a commit in the factory's git (`SPEC-001/T-01: started by Diego`,
`agent: hire Caio (Python Developer)`...), so the team's entire history can be audited with `git log`.

## Providers and PR hosts

**Session providers**

| Provider | How it runs | Context and cost |
|---|---|---|
| **Claude Code** | Long-lived process in headless mode (`stream-json` over stdin), resumable with `--resume` | Window measured every turn; automatic renewal through a handoff; cost in US$ reported by Claude Code itself |
| **Cursor** | One `agent -p` process per turn, with `--resume` | Cursor manages its own window; cost US$ 0 (subscription) or estimated through `prices_usd_per_mtok` |
| **OpenCode** | One `opencode run --format json` process per turn, with `--session`; model in the `provider/model` format | Window measured at every step; cost in US$ reported by OpenCode |
| **Antigravity** | Long-lived `agy acp` process (Agent Client Protocol): MCPs and context per session, resumable with `session/load`; from the `rules` level, inside the system sandbox | Window measured every turn; cost US$ 0 (Google plan) or estimated through `prices_usd_per_mtok` |

**PR hosts** (`host: auto` picks based on the target's remote)

| Host | How |
|---|---|
| GitHub | `gh pr create` and `gh pr merge`. Since GitHub does not let you approve your own PR, the agent's review becomes a comment. |
| Azure DevOps | `az repos pr`. Branch policies can leave the spec in `awaiting_policy`. |
| Local | No remote: the PR is a record in `.runtime/prs/` and the merge is a fast-forward of the base branch. |

## Security

- Everything listens only on `127.0.0.1`.
- Each session gets its own token for the factory MCP, revoked when the session ends. The admin
  MCP uses a separate token, stored with `0600` permissions and compared in constant time.
- Agents run with broad permissions, without asking for confirmation for each command, which is what lets them
  work unsupervised. **Use it on repositories and machines you trust** and set a budget.
- Denied commands: the `sandbox` section of `FACTORY.md` lists shell commands that no agent runs.
  The default is `dark-factory`, `sudo`, `git push`, `git rebase` and `git worktree`: the remote git and the worktrees
  belong to the orchestrator. Claude gets the list as `deny` permission rules (they apply even without asking for
  confirmation) and Cursor as `Shell(...)` in `.cursor/cli.json`. Like the checks, the list is read from the committed
  version.
- Inside an agent session (`DARK_FACTORY_AGENT` in the environment), the CLI refuses `serve`, `init`,
  `stop` and `factory new`.
- `start_task` does not delete work: if the assignee's worktree has files or commits not yet
  integrated, the call is refused with the list, and the agent chooses `keep` or `discard`.
- Content shown in the UI is always escaped, including titles and messages coming from the agents.

## Known limitations

- **Alpha status:** the API, the file format and the CLI may still change.
- **Systems:** Linux (including WSL) and macOS. CI runs Linux on every PR and macOS weekly. On Windows, use WSL.
- **Isolation:** at the `rules` level (the default), file tools are confined to the agent's folder,
  but a shell command can still read outside it by another route. The `sandbox` level closes that with the
  operating system's sandbox; at that level, Cursor and OpenCode still stay at `rules`. Antigravity works the other
  way: its file tools ignore rules, so from the `rules` level it runs in the system sandbox. The network is not isolated.
  Details in [docs/ISOLATION.md](https://github.com/FERRARINI1234/dark_factory/blob/main/docs/ISOLATION.md).
- **CLI versions:** the stream format changes between versions. `dark-factory check-providers` runs a
  minimal real turn on each installed CLI (a few cents), resumes the session and checks text, usage,
  `session_id` and cost. The version that passes is recorded in `~/.dark_factory/providers.json`, and `doctor`
  warns when the installed one is different.
- **Skills** per agent are declarative: they go into its context, without activating real Claude Code skills.
- **Assigned MCPs** take effect from the report's next session; the session in progress is not restarted.
- **Cursor:** MCP tool calls do not show up in the agent's chat, because the CLI does not emit them in the
  stream.

## Upgrading from 0.6

In 0.7 everything is in English with simple business names: code, file format, CLI, MCP tools, API, UI, skills
and commands. Your factories move over on their own:

- **Opening a 0.6 factory migrates it.** Any command that opens it (`serve`, `status`, the admin MCP, the
  dashboard...) renames folders, files, front matter keys and values, knowledge links and relations and the
  `.runtime` files, sets `language: pt-BR`, and commits the result as `migrate to 0.7 format` in the factory's
  git.
- **By hand:** `dark-factory migrate [--factory <name-or-folder>] [--dry-run]`; `--dry-run` lists what would
  change without touching anything.
- **Commit first.** The factory repository must have no uncommitted changes, or the migration stops and asks
  you to commit or discard them.
- **Skills and commands.** The old Claude Code and Cursor skills and commands in `~/.claude` and `~/.cursor`
  are replaced by the new ones: commands `df-request`, `df-diagnose`, `df-team`, `df-message`, `df-start`,
  `df-pause`, `df-resume` and `df-status`; skills `dark-factory-setup`, `dark-factory-diagnose`,
  `dark-factory-team` and `dark-factory-operate`. A per-project install (`connect --project`) in the
  factory's target repository is not touched: the migration names it and the command to run,
  `dark-factory connect claude --project <repo>` (or `cursor`), which replaces the old names.
- **Scripts.** The old command names, flags, API routes and MCP tool names are gone, with no aliases; see the
  [CHANGELOG](https://github.com/FERRARINI1234/dark_factory/blob/main/CHANGELOG.md).

## Development

To contribute, see [`CONTRIBUTING.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/CONTRIBUTING.md): setup, CI checks, conventions and the real smoke test.
The architecture fits on one page in [`docs/ARCHITECTURE.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/docs/ARCHITECTURE.md), and
[`docs/NEW_PROVIDER.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/docs/NEW_PROVIDER.md) shows how to add a provider. Security issues go
through the private reporting described in [`SECURITY.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/SECURITY.md).

```bash
uv sync
uv run pytest -q                 # unit, integration and E2E
uv run ruff check src tests
uv run mypy                      # strict
```

The same trio runs on GitHub Actions on every push and PR (`.github/workflows/ci.yml`). Each layer runs
on its own with `uv run pytest -m unit`, `-m integration` or `-m e2e`. [`tests/README.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/tests/README.md)
explains how the suite is organized, the helpers and how to write a new test.

The E2E tests use a scripted `FakeAdapter`, which also simulates hung turns and providers that go down,
and walk through the whole flow against real git repositories in temporary folders, without spending tokens. The
continuous-use one goes through two specs in a row, external commits on the base, parallel tasks, checks that
fail, a stuck turn and a factory restart.

```
src/dark_factory/
├── domain/        models and state machines
├── store/         state in .md + front matter, factory registry, 0.6 migration
├── git_svc/       bare clone, worktrees, integration with squash
├── catalog/       roles
├── prompting/     composition of each session's context
├── providers/     Claude, Cursor, OpenCode, Antigravity (ACP) and Fake adapters, isolation
├── mcp_server/    factory MCP (the agents' tools)
├── orchestrator/  sessions, watchdog, resume, inboxes, scheduler, brakes, spec flow
├── quality/       deterministic checks
├── host_svc/      GitHub, Azure DevOps and local
├── knowledge/     project knowledge: notes, graph, queries, history
├── telemetry/     traces, tokens and cost
├── notify/        notifications
├── admin/         factory creation, admin MCP, overview, report, connecting clients
├── api/           REST + SSE
├── ui/            web interface (HTML, CSS and JS, no build)
└── cli.py         the dark-factory command

integrations/      skills and commands for Claude Code and Cursor (installed by `dark-factory connect`)
```

Contributions are welcome: open an issue or a PR.

### Publishing a release

A `v*` tag triggers the [`release.yml`](https://github.com/FERRARINI1234/dark_factory/blob/main/.github/workflows/release.yml) pipeline: it runs the CI checks, builds the package,
checks that it installs, publishes to TestPyPI and, after approval in the GitHub `pypi` environment, to PyPI. Publishing
uses Trusted Publishing (OIDC), with no stored token. The version history is in
[`CHANGELOG.md`](https://github.com/FERRARINI1234/dark_factory/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/FERRARINI1234/dark_factory/blob/main/LICENSE) © 2026 Diego Ferrarini. Use, modify and redistribute freely.
