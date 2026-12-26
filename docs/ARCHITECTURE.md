# Architecture

Dark Factory runs a team of AI *agents* on your machine. Each agent is a session of an agent CLI
(Claude Code, Cursor, OpenCode or Antigravity) working in its own git worktree. Agents talk only through the factory's MCP
tools; the orchestrator wakes them when a message arrives and enforces the rules (checks, review, budget,
isolation).

## Modules

```text
                       ┌──────────────── interfaces ────────────────┐
                       │  cli.py      api/ (REST + SSE + UI)        │
                       │  admin/mcp_admin.py (MCP for your IDE)     │
                       └───────────────┬────────────────────────────┘
                                       │ admin/ (service, quickstart, team templates, overview)
                                       ▼
┌──────────────┐   messages   ┌──────────────────── orchestrator/ ─────────────────────┐
│ mcp_server/  │◀────────────▶│ runtime   ─ wires everything for one factory           │
│ tools the    │              │ scheduler ─ wakes agents with pending mail             │
│ agents use   │              │ supervisor─ one session per agent, turns, stalls       │
└──────┬───────┘              │ spec_flow ─ spec life: integrate, QA, PR, merge        │
       │                      │ brakes · budget · idle · watchdog · retry              │
       │                      └─────┬──────────────┬───────────────┬──────────────────┘
       ▼                            ▼              ▼               ▼
┌──────────────┐  ┌───────────────────┐ ┌──────────────┐ ┌──────────────────────┐
│ store/       │  │ providers/        │ │ git_svc/     │ │ host_svc/            │
│ Markdown +   │  │ claude · cursor · │ │ worktrees ·  │ │ local · github ·     │
│ front matter │  │ opencode · agy ·  │ │ integration  │ │ azure_devops (PRs)   │
│ in git       │  │ acp · fake · iso. │ └──────────────┘ └──────────────────────┘
└──────────────┘  └───────────────────┘
   domain/ (models, state machines) · quality/ (checks) · telemetry/ · knowledge/ · notify/
```

- **domain/** holds the dataclasses (`Factory`, `Agent`, `Spec`, `Task`, `Message`, `Request`) and the allowed
  state transitions. It imports nothing else from the package.
- **store/** reads and writes the factory as files and commits each change to the factory's own git. The
  `.runtime/` folder (inboxes, sessions, spans, timelines, checks logs, PR records) is not versioned.
  `store/migration.py` moves a 0.6 factory to the current format when it is opened (`open_factory`); it is the
  only module that knows the old names.
- **providers/** adapts each agent CLI to one protocol, `ProviderAdapter`: start, send, interrupt, stop and a
  stream of `AdapterEvent`s (text, tool use, usage, end of turn).
- **orchestrator/** is the only place that decides *when* something happens. Agents decide *what* to do.
- **telemetry/** records spans (one per turn, with tokens and cost) and the per-spec timeline; `metrics`
  aggregates them by agent, model and provider.
- **knowledge/** is the project's long-term memory: notes, decisions and the history of every merged spec.
- **admin/** holds what the interfaces share: factory creation, team templates, the board, the spec history, the
  delivery report and the connection of Claude Code and Cursor.

## The life of a spec

```text
request ─▶ Supervisor writes the spec and its tasks ─▶ assigns each task
   task: agent works in worktrees/<agent>/<spec> ─▶ commit ─▶ checks ─▶ integrated into the spec branch
   all tasks integrated ─▶ [QA, optional] ─▶ PR opened ─▶ Reviewer approves or requests changes
   approved ─▶ approval mode: auto merge │ owner approves │ owner merges on the host
   merged ─▶ worktrees removed ─▶ spec archived ─▶ history note in knowledge/history/
```

1. A request enters through `dark-factory request`, the UI or the admin MCP and goes to the Supervisor.
2. The Supervisor creates the spec and its tasks with MCP tools; each task is one commit by one agent.
3. When an agent finishes a task, its manager integrates it and the orchestrator runs the checks (the target's
   test command, inside the isolation boundary). If they pass, the commit is integrated into
   `factory/<spec>/integration`; if not, the task goes back with the checks output.
4. When every task is integrated, the optional QA step runs; then the factory opens one PR for the spec.
5. The Reviewer reviews the whole PR. Requested changes become new tasks.
6. The approval mode decides the merge. After it, the factory cleans up and writes the spec's history note.

Brakes stop work at any point: the factory budget pauses the factory, the per-spec budget holds only that spec, a
stuck agent is flagged by the watchdog, and an idle agent may be dismissed by its manager.

## Rules that keep it simple

- One process per factory (`dark-factory serve`), bound to 127.0.0.1.
- Everything a human may want to read or fix is a Markdown file.
- The orchestrator never asks an LLM to decide a rule that code can check.
- The product is in English; the agents' work follows the factory's `language`.
