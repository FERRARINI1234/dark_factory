# Architecture

dark_factory runs a team of AI agent *personas* on your machine. Each persona is a session of an agent CLI
(Claude Code or Cursor) working in its own git worktree. Personas talk only through the factory's MCP tools;
the orchestrator wakes them when a message arrives and enforces the rules (gates, review, budget, isolation).

## Modules

```text
                       ┌──────────────── interfaces ────────────────┐
                       │  cli.py      api/ (REST + SSE + UI)        │
                       │  admin/mcp_admin.py (MCP for your IDE)     │
                       └───────────────┬────────────────────────────┘
                                       │ admin/ (service, quickstart, team models, panorama)
                                       ▼
┌──────────────┐   messages   ┌──────────────────── orchestrator/ ─────────────────────┐
│ mcp_server/  │◀────────────▶│ runtime   ─ wires everything for one factory           │
│ tools the    │              │ scheduler ─ wakes personas with pending mail           │
│ personas use │              │ supervisor─ one session per persona, turns, stalls     │
└──────┬───────┘              │ spec_flow ─ spec life: integrate, QA, PR, merge        │
       │                      │ brakes · orcamento · ociosidade · watchdog · retry     │
       │                      └─────┬──────────────┬───────────────┬──────────────────┘
       ▼                            ▼              ▼               ▼
┌──────────────┐  ┌───────────────────┐ ┌──────────────┐ ┌──────────────────────┐
│ store/       │  │ providers/        │ │ git_svc/     │ │ host_svc/            │
│ Markdown +   │  │ claude · cursor · │ │ worktrees ·  │ │ local · github ·     │
│ front matter │  │ fake (tests)      │ │ integration  │ │ azure_devops (PRs)   │
│ in git       │  │ contract check    │ └──────────────┘ └──────────────────────┘
└──────────────┘  └───────────────────┘
   domain/ (models, state machines) · quality/ (gates) · isolamento.py · telemetry/ · brain/ · notify/
```

- **domain/** holds the dataclasses (`Fabrica`, `Persona`, `Spec`, `Tarefa`, `Mensagem`) and the allowed state
  transitions. It imports nothing else from the package.
- **store/** reads and writes the factory as files and commits each change to the factory's own git. The
  `.runtime/` folder (mailboxes, spans, timelines, PR records) is not versioned.
- **providers/** adapts each agent CLI to one protocol, `ProviderAdapter`: start, send, interrupt, stop and a
  stream of `AdapterEvent`s (text, tool use, usage, end of turn).
- **orchestrator/** is the only place that decides *when* something happens. Personas decide *what* to do.
- **telemetry/** records spans (one per turn, with tokens and cost) and the per-spec timeline; `metricas`
  aggregates them by persona, model and provider.
- **brain/** is the project's long-term memory: notes, decisions and the history of every merged spec.

## The life of a spec

```text
demand ─▶ Supervisor writes the spec and its tasks ─▶ delegates each task
   task: persona works in worktrees/<persona>/<spec> ─▶ commit ─▶ gate ─▶ integrated into the spec branch
   all tasks integrated ─▶ [QA, optional] ─▶ PR opened ─▶ reviewer persona approves or requests changes
   approved ─▶ approval mode: automatic merge │ owner approves │ owner merges on the host
   merged ─▶ worktrees removed ─▶ spec archived ─▶ history note in the brain
```

1. A demand enters through `dark-factory demanda`, the UI or the admin MCP and goes to the Supervisor.
2. The Supervisor creates the spec and its tasks with MCP tools; each task is one commit by one persona.
3. When a persona finishes a task, the orchestrator runs the gate (the target's test command, inside the
   isolation boundary). If it passes, the commit is integrated into `factory/<spec>/integracao`; if not, the
   task goes back with the gate output.
4. When every task is integrated, the optional QA step runs; then the factory opens one PR for the spec.
5. The reviewer persona reviews the whole PR. Requested changes become new tasks.
6. The approval mode decides the merge. After it, the factory cleans up and writes the spec's history note.

Brakes stop work at any point: the global spending cap pauses the factory, the per-spec cap holds only that
spec, a stalled persona is flagged by the watchdog, and an idle persona may be dismissed by its superior.

## Rules that keep it simple

- One process per factory (`dark-factory serve`), bound to 127.0.0.1.
- Everything a human may want to read or fix is a Markdown file.
- The orchestrator never asks an LLM to decide a rule that code can check.
