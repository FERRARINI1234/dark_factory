<div align="center">

# dark_factory

[Português](README.pt-BR.md) · **English**

**A local factory of AI agents that work like a real team.**

You describe what you need. A Supervisor writes the spec, breaks it into tasks, hires specialists,
delegates, reviews and integrates. A reviewer approves the PR and the merge lands on `main`.
It works with **Claude Code**, **Cursor** and **OpenCode**. Each agent works in its own worktree, and **git is the source of truth**.

The CLI, the UI and the agents' prompts are in Portuguese for now; an English interface is planned.

![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)
![MIT License](https://img.shields.io/badge/license-MIT-green)
![Providers](https://img.shields.io/badge/providers-Claude%20Code%20%7C%20Cursor-8A2BE2)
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
- [Demands: where work comes in](#demands-where-work-comes-in)
- [Personas and base agents](#personas-and-base-agents)
- [The browser interface](#the-browser-interface)
- [The project brain](#the-project-brain)
- [Persona tools (factory MCP)](#persona-tools-factory-mcp)
- [Manage from your Claude Code or Cursor](#manage-from-your-claude-code-or-cursor)
- [Manage by conversation (admin MCP)](#manage-by-conversation-admin-mcp)
- [Factory configuration](#factory-configuration)
- [Layout of a factory](#layout-of-a-factory)
- [Providers and PR hosts](#providers-and-pr-hosts)
- [Security](#security)
- [Known limitations](#known-limitations)
- [Development](#development)
- [License](#license)

---

## Why it exists

A single agent solves tasks. Real work needs **organization**: someone who understands the demand,
splits the work, picks who does what, follows up, reviews and only lets in what is ready.

dark_factory builds that organization out of AI agents:

- **A real hierarchy.** Manager, supervisor, developers, QA, reviewer. Each superior instructs and
  steps into the sessions of their subordinates, and nobody talks outside their own line.
- **Engineering discipline.** 1 task = 1 commit. 1 spec = 1 PR. The merge only happens with the
  reviewer's approval.
- **Memory that stays.** Each persona has a UUID (its "ID number") and `.md` files with who it is, what it
  has done and what it has learned, and it carries that into the next specs.
- **No database.** All state lives in Markdown, in the factory's own git: you can read,
  edit, audit and version it.
- **Autonomous, but under control.** Pause, stop and a spending cap in dollars.
- **Checked by something that is not an LLM.** A deterministic gate (your test suite) runs before each
  integration and before the merge; what does not pass does not get in.

## Features

| | |
|---|---|
| **Persona hierarchy** | Any depth (Manager → PO → Supervisor → Devs → QA). The boss delegates, follows up, sends work back and steps in. |
| **Multi-provider** | Claude Code and Cursor in the same factory, each persona with its own model (e.g. Opus for the Supervisor, Haiku for the devs, Composer in Cursor). |
| **Autonomous hiring** | With "can hire" turned on, a persona creates subordinates as the demand requires, up to a limit per boss. |
| **Skills and MCPs assigned by the boss** | A superior grants or removes skills and MCPs for those below them, from a factory catalog. |
| **One worktree per persona** | Each agent works in isolation; the boss integrates with a squash. |
| **Full spec flow** | Demand → spec → tasks → execution → integration → PR → review → merge → cleanup. |
| **Reviewer agent** | Reviews the diff, runs the tests, approves or requests changes, which become new tasks. |
| **Context control** | Maximum window per persona. When it reaches the limit (80% by default), the persona writes a handoff and the session is renewed without losing the thread. |
| **Memory in `.md`** | `PERSONA.md`, `MEMORIA.md` (learnings) and `TAREFAS.md` (history) for each persona. |
| **Project brain** | A graph of Markdown notes on business, architecture, patterns, operations, code and history, plus external KBs and the target repository's documentation. Personas query it and write to it through tools; the map goes into every persona's prompt. |
| **Browser UI** | Live hierarchy with each persona's current task, time, tokens, cost and context, a kanban of the specs and chat with any persona. |
| **Several demand channels** | UI, terminal, file, chat with the Supervisor and your own Claude Code via MCP. |
| **Manage from the UI, the terminal or by conversation** | Create, edit and disable personas and base agents in the browser, in the CLI or from your Claude Code or Cursor, with ready-made `/df-*` skills and commands (`dark-factory conectar`). |
| **Brakes** | Pause and resume at any time; the spending cap pauses the factory on its own. |
| **Deterministic gates** | A command of yours (e.g. `uv run pytest -q`) runs with the squash applied, before each task commit, and again before the merge. If it fails, nothing gets in, and the task goes back to the executor with the output. |
| **Always-current base** | Each spec starts from a freshly fetched base and is rebased onto it before the PR and the merge. A conflict becomes a task for the Supervisor. |
| **Resilience** | Turn watchdog, automatic resume when the provider goes down, a "stuck" persona with a button to resume it, and resumption of open work after the factory restarts. |
| **PR hosts** | GitHub (`gh`), Azure DevOps (`az repos`) or local, with no remote at all. |

## How it works

```mermaid
flowchart LR
    V([Você]) -- demanda --> S[Supervisor]
    S -- cria spec e tarefas --> SP[(specs/)]
    S -- contrata e delega --> D1[Dev A<br/>Claude Haiku]
    S -- delega --> D2[Dev B<br/>Cursor Composer]
    D1 -- 1 commit no worktree --> S
    D2 -- 1 commit no worktree --> S
    S -- integra com squash --> I[branch da spec]
    I -- spec concluída --> PR{{PR}}
    R[Revisor de PR] -- aprova ou pede mudanças --> PR
    PR -- merge --> M[(main do repositório alvo)]
```

**A single orchestrator** (FastAPI + uvicorn on `127.0.0.1`) is the only process that writes to the factory's
files. Personas do not edit the state directly: they act only through the tools of the **factory MCP**,
which validates hierarchy, permissions and transitions. The LLM decides; the orchestrator executes.

The life cycle of a spec:

```mermaid
sequenceDiagram
    participant U as Você
    participant S as Supervisor
    participant D as Desenvolvedor
    participant R as Revisor
    participant G as Git
    U->>S: demanda
    S->>S: criar_spec + criar_tarefa
    S->>D: delegar_tarefa (T-01)
    D->>G: iniciar_tarefa (worktree próprio)
    D->>G: commit
    D->>S: reportar_conclusao
    S->>G: integrar_tarefa (squash "T-01: ...")
    Note over S,G: todas as tarefas em done → spec concluída
    G->>R: PR aberto
    R->>G: revisar_pr (aprovado)
    G->>G: merge na main + limpeza de worktrees e branches
```

If the reviewer requests changes, the spec goes back to "in progress", the Supervisor creates new tasks and the cycle
repeats until approval.

**What the orchestrator guarantees on its own**, without relying on the LLM:

- **Integration gate.** With `gates` configured, `integrar_tarefa` (integrate task) applies the squash, runs the command in the
  integration worktree and only then commits. If it fails, it undoes the squash and returns the task to the executor with
  the last lines of the output and the path to the log (`.runtime/gates/`).
- **Sync with the base.** When the last task is integrated, the factory fetches the base and rebases the
  spec branch. On a conflict, the rebase stays stopped and the Supervisor gets the system task
  "Sincronizar com a base" (sync with the base), which ends with `concluir_sincronizacao`. The same check runs before the merge
  if the base moved during the review.
- **Merge gate.** After the sync, the gate runs again. If it fails, the spec goes back to "in
  progress" with the task "Corrigir falha do gate de merge" (fix merge gate failure).
- **Merge approval.** With `aprovacao: automatica` (the default), the factory merges whatever the reviewer approves,
  with nobody involved. With `dono` (owner), the approved spec stays `aguardando_dono` (waiting for the owner) until you decide with the card's buttons, with
  `dark-factory aprovar SPEC-003 [--reprovar "motivo"]` or with `admin_aprovar_spec`, `admin_liberar_spec`; each rejection
  reason becomes a task. With `host`, the PR stays open and the merge is yours on GitHub or Azure DevOps; the
  factory checks every 2 minutes and, once merged, does the cleanup and the brain note (closed without a merge, it archives the spec).
- **Per-spec cap (optional).** With `teto_por_spec_usd`, a spec whose spending (the turns of whoever works on
  its tasks) reaches the cap is blocked: its messages are kept and nobody is woken up by them, and
  whoever was in a turn finishes that turn. The other specs carry on. The owner releases it with
  `dark-factory spec liberar SPEC-003 --mais 5`, with the button on the card or with `admin_liberar_spec`.
- **QA (optional).** After the merge gate and before the PR. With only `comando_qa`, it is one more gate: if
  it fails, it becomes the task "Corrigir falha do comando de QA" (fix QA command failure). With the `qa` persona, the spec goes to `em_qa`, and
  the persona gets the integration worktree and the command output. It decides with `qa_aprovar` (the PR opens) or
  `qa_reprovar(motivos)`: each reason becomes a fix task and, once those are integrated, the spec goes back to QA.
- **Sessions that do not vanish.** A turn longer than `timeout_turno_s` gets a status request; with no answer,
  the persona becomes **stuck**, its boss is notified and the slot is freed. If the provider process dies, the
  session is resumed with the same `sessao_id`, with increasing waits, up to 3 times. When the factory restarts, anyone
  who had open work resumes their own session with the list of pending items.

## Installation

**Requirements**

- Linux (including WSL) or macOS
- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- git
- [Claude Code](https://code.claude.com), authenticated (`claude`)
- Optional:
  - [Cursor CLI](https://cursor.com/cli) (`agent`, already logged in with `agent login`) for personas on Cursor
  - [OpenCode](https://opencode.ai) (`opencode`, with the LLM provider's credentials configured) for personas
    on OpenCode
  - `gh`, authenticated, for PRs on GitHub
  - `az` with the `azure-devops` extension for PRs on Azure DevOps

**Install**

From PyPI (from 0.5.0 on) or straight from GitHub:

```bash
uv tool install dark-factory                                              # PyPI
uv tool install git+https://github.com/FERRARINI1234/dark_factory.git     # GitHub, a versão da main
```

Or from a clone:

```bash
git clone https://github.com/FERRARINI1234/dark_factory.git
cd dark_factory
uv tool install .        # instala o comando dark-factory
dark-factory init        # prepara ~/.dark_factory
dark-factory doctor      # confere git, claude, cursor, opencode, gh e az
dark-factory verificar-provedores   # turno real mínimo em cada CLI: confere o stream (alguns centavos)
dark-factory conectar claude   # opcional: skills, commands /df-* e MCP no seu Claude Code (ou: cursor)
```

If you would rather not install it, run `uv sync` and use `uv run dark-factory ...`.

## Getting started

**The shortest path** is `quickstart`, which asks for the minimum (repository, name, team template, test
command, cap, isolation) and detects the test command from the repository's language:

```bash
dark-factory quickstart                         # interativo; --sim aceita todos os padrões
dark-factory quickstart --repo git@github.com:voce/seu-app.git --modelo feature --teto 20 --sim
```

From the IDE, `/df-iniciar` runs the same conversation in the Claude Code or Cursor chat and creates the factory without you
opening the terminal (it uses `dark-factory quickstart --detectar --json` and the non-interactive mode).

The manual step-by-step, for those who want to control every option:

**1. Create a factory pointing at the repository the agents will work on**

```bash
dark-factory factory new ~/fabricas/alfa \
  --nome Alfa \
  --repo git@github.com:voce/seu-app.git \
  --catalogo claude:~/.claude/agents \
  --gate "uv run pytest -q" \
  --teto 20
```

This creates the factory folder with its own git, a bare clone of the target and two ready-made personas:

- **Supervisor** (Claude Opus), which can hire subordinates;
- **PR reviewer** (Claude Sonnet).

`--catalogo` (catalog) points to agent folders you already have (for example, your Claude Code agents) to
serve as a base for the personas. `--gate` is the command that must pass before each integration and each
merge (use the target's test suite). `--teto` (cap) pauses the factory when it reaches US$ 20.

**Team templates.** `--modelo` (template) replaces the two personas with a ready-made team, with hierarchy, roles and
generic base agents (MIT) copied into `agentes/`. `dark-factory factory modelos` lists the available ones:

| Template | Team |
|---|---|
| `feature` | Supervisor, PR reviewer, two devs, QA and Librarian |
| `bugfix` | Supervisor, PR reviewer, one dev and a QA who reproduces the bug |
| `refatoracao` | Supervisor, demanding PR reviewer, two devs and Librarian |

In a factory that already exists, `admin_aplicar_modelo` (admin MCP) hires the template's personas and
fills the empty roles; whoever is already Supervisor or reviewer stays.

**2. Start the factory**

```bash
dark-factory serve --fabrica ~/fabricas/alfa
# dark_factory · Alfa → http://127.0.0.1:7800
dark-factory stop --fabrica ~/fabricas/alfa    # para o serve e encerra as sessões das personas
```

`dark-factory status` shows the overview in the terminal (team, open specs, stuck personas and waiting
demands), even when the factory is down; `--spec SPEC-001 --linha` shows the spec's tasks and timeline.
`dark-factory quadro` shows the task board of all open specs (to do, in progress, blocked, done), with the time
each task has been in its column and what is stalled; `--so-andamento` keeps only the tasks in progress.
`dark-factory spec lineage SPEC-001` shows everything that happened in a spec, open or merged: its numbers, its
stages, each task and the commits, including the replaced ones (an attempt sent back, a commit rewritten by a
rebase on the base branch).
`dark-factory relatorio --periodo 30d` prints the delivery report of the period in Markdown (`--csv` for one line
per delivered spec, `--json` for the API shape): specs delivered (by merge date) and opened, pull requests opened,
merged and closed without merge, approval on the first review, median time from demand to merge, cost, where the
time of the specs goes and the table of delivered specs.
`dark-factory metricas --desde 7d` shows, per persona, model and
provider, the completed tasks, the tasks sent back, the approval rate of reviewers, the cost and time per
task and the tokens.

**Shutting down loses nothing.** Specs, tasks, personas, memories, ADRs and notes are `.md` files committed to the factory's
git, and the code lives in the worktrees and in the target repository. On the next start, anyone who had open
work resumes their own session with the list of what was pending. The only thing lost is the reply the provider
was writing at the moment of shutdown.

A factory runs one `serve` at a time: a second one is refused. If `serve` dies without closing the sessions
(`kill -9`, machine crash), the next start, or `stop`, closes the leftover ones.

**3. Ask for something**

```bash
dark-factory demanda "Exportar trace em JSON" \
  --texto "Endpoint /trace.json que devolve os spans da execução, com teste."
```

Open `http://127.0.0.1:7800` and follow along: the Supervisor creates the spec, hires whoever it needs, delegates and
integrates, and the PR is reviewed and merged.

> **Tip:** to spend less while experimenting, switch the models:
> `dark-factory persona edit Supervisor --modelo claude-sonnet-5-6` and
> `dark-factory persona edit Revisor --modelo claude-haiku-5-5`.

## Demands: where work comes in

| Channel | How |
|---|---|
| **UI** | **+ Nova demanda** (new demand) button |
| **Terminal** | `dark-factory demanda "o que você precisa"`, with `--texto "..."` or `--arquivo pedido.md` if you want to separate title and description; priority with `--prioridade alta` |
| **File** | Drop a `.md` into the factory's `demandas/entrada/` |
| **Chat** | Talk to the Supervisor through the UI or with `dark-factory chat Supervisor` |
| **Your Claude Code** | The `registrar_demanda` tool of the admin MCP |

The running factory picks up new demands, hands them to the Supervisor and moves them to `demandas/aceitas/`.

**Which factory.** Without `-f`, `dark-factory demanda` (demand) picks in this order: the factory named in the text ("no
Beta, corrigir o login"), the one in the current folder (the target repository or the factory folder) and the only registered one. When
in doubt, it lists the options and asks. `/df-demanda` follows the same order and asks in the chat.

**New project.** For something that does not exist yet, the factory is created along with it:

```bash
dark-factory demanda "Criar uma loja com cadastro de produtos" --novo-projeto Loja            # repositório local
dark-factory demanda "..." --novo-projeto Loja --host github                                   # ou no GitHub
dark-factory demanda "..." --novo-projeto Loja --host azure --azure minha-org/meu-projeto      # ou no Azure DevOps
```

The command creates the repository (README, `.gitignore` and the initial commit), the factory with the
`quickstart` defaults (`--modelo` picks the team) and registers the demand. Then just start it with `dark-factory serve`.

**Issue, when there is one.** A reference in the text (`#12`, the URL of a GitHub issue or of an Azure
DevOps work item) is read by `gh` or `az`: title and body go into the demand, with the link. The spec's PR carries
`Closes #12` (GitHub) or the link to the work item (Azure DevOps), and the factory comments on the issue when it opens the PR.

## Personas and base agents

A **persona** is a base agent with an identity:

```
persona = agente-base (.md) + nome + função + provedor/modelo + skills + MCPs + chefe + memória
```

The **base agent** is a `.md` with the instructions for the role, like Claude Code agents. It can come:

- from the factory's `agentes/`;
- from an external catalog (`--catalogo`);
- from a direct path to a `.md`.

The same base agent can serve several personas. The UI warns you when you edit a shared agent and
offers to duplicate it just for that persona.

**From the terminal**

```bash
dark-factory persona list
dark-factory persona new Diego \
  --funcao "Engenheiro de Dados" \
  --agente python-developer \
  --chefe Supervisor \
  --provedor claude --modelo claude-haiku-5-5 \
  --skill python --skill design-patterns \
  --mcp context7 \
  --contexto 120000
dark-factory persona edit Diego --contexto 80000 --pode-criar
dark-factory persona edit Diego --personalidade "Tom: direto. Valores: testes antes do código."
dark-factory persona disable Diego          # a memória e os arquivos ficam
dark-factory persona retomar Diego          # destrava uma persona travada

dark-factory agente list                    # agentes-base e quem usa cada um
dark-factory agente show python-developer
dark-factory agente edit python-developer   # abre no $EDITOR
```

To create a persona on Cursor, just change the provider:

```bash
dark-factory persona new Caio --funcao "Desenvolvedor Python" --agente python-developer \
  --chefe Supervisor --provedor cursor --modelo composer-2.5
```

**Through the hierarchy itself:** a persona with "can hire" creates subordinates with `criar_persona`, and the boss
adjusts the team's abilities with `designar_habilidades`.

**Awaiting orders.** A persona with no open task is in the "awaiting orders" state: it does not look for work
or explore the machine, it only answers what it is asked. After `ociosidade_max_h`, its boss is notified
once and can assign a task or dismiss it with `dispensar_persona`. Dismissal disables the persona,
like `persona disable`, and keeps its memory and files. The Supervisor, the PR reviewer and QA do not count
toward this.

**Personality and memory.** `PERSONA.md` can have a `## Personalidade` (personality) section (tone, values, work
style, collaboration), editable in the UI, with `dark-factory persona edit Diego --personalidade "..."` or by the
boss, with `ajustar_personalidade`. `MEMORIA.md` is the personal memory, in four sections: About the project,
Owner's preferences, Learnings and Mistakes to avoid. When it goes over `limite_memoria_linhas` (200), the
persona consolidates it in the handoff: what applies to everyone moves up to the brain and the memory is rewritten, trimmed.

## The browser interface

**Several factories.** `dark-factory painel` opens at http://127.0.0.1:7799 a light, read-only dashboard with all
the factories on this machine: status, open specs, what is waiting for the owner, stuck personas and the spending of each
one, with the summed total and a link to the UI of each running factory. In the terminal, `dark-factory status --fabricas`
shows the same as text (and it is what `status` without `-f` shows when there is more than one factory).

The address is `http://127.0.0.1:7800`, served by `dark-factory serve` itself:

| View | What it shows |
|---|---|
| **Fábrica** (Factory) | Overview: total cost and specs in progress. Pause and resume sit at the top of every screen. |
| **Specs** | Kanban of the tasks (todo, doing, block, done) of each spec, with the PR status. **Linha do tempo** (timeline) opens the panel with each event of the spec (tasks, gates, tasks sent back, QA, PR, review, merge and stalls) and the accumulated cost. **Lineage** opens the spec's page: numbers (tasks, commits with lines added and removed, returns, gates, reviews, duration, cost and the task that spent most), the path from demand to merge, each task over time with what happened in it, and the commits, with a link to each one on GitHub or Azure DevOps. Commits are recorded as they happen, so the lineage survives the removal of worktrees and branches after the merge |
| **Quadro** (Board) | All tasks of all open specs in four columns (to do, in progress, blocked, done), live. Each card shows the spec, the owner and provider, the time in the column, a running gate and why it is stalled (no activity from the task or its owner for longer than 4× the turn timeout in progress; a running gate never counts as stalled, or than `ociosidade_max_h` blocked, or a stuck owner). Filters by spec and owner, swimlanes by spec, WIP per persona. Read-only: clicking a card opens its history and a button to chat with the owner |
| **Execução** (Execution) | The live hierarchical tree: who is working, on which task, for how long, tokens, cost and context usage |
| **Equipe** (Team) | The hierarchy as a tree, with **+ Nova persona** and, on each row, **Editar** and **Desativar/Reativar** (edit, disable/re-enable). The form suggests models based on the provider and offers the skills and MCPs from the factory catalog. Clicking a persona shows its memory (`PERSONA.md`, `MEMORIA.md`, `TAREFAS.md`). |
| **Agentes** (Agents) | Base agents in `.md`, with editing, duplication and a shared-agent warning |
| **Métricas** (Metrics) | Table sortable by persona, model or provider (completed, sent back, reviewer approval, cost and time per task, tokens), with a time window and the cost per task of each model |
| **Relatório** (Report) | How much the factory delivered in 7, 30 or 90 days or all time: specs delivered and opened, pull requests opened, merged and closed, approval on the first review, median demand → merge, cost, pull requests per week, where the time of the specs goes (tasks, sync and PR, QA, PR review, waiting for the owner) and the delivered specs, each one linked to its lineage. Each number shows the change against the previous period of the same length. Exports to CSV and Markdown |
| **Cérebro** (Brain) | The browsable graph of the brain: search, filter by region, reading a note with clickable relations and the summary of curation gaps |
| **Arquivos** (Files) | Browsing of the factory's `.md` files: specs, brain, memories |
| **Chat** | Click a persona to open its chat in a new tab; the message goes into its session. A stuck persona shows the **Retomar persona** (resume persona) button |

Everything updates in real time over Server-Sent Events.

## The project brain

Each factory has a brain in `cerebro/`: Markdown notes with frontmatter (type, title, description, sources,
confidence) and a `## Relações` (relations) section with typed links, such as `- aplica_se_a [[negocio/entidades/pedido]]`.
The folder opens in Obsidian as a graph, with no conversion.

```
cerebro/
├── MAPA.md            o projeto em uma página: entra no prompt de todas as personas
├── negocio/           glossário, entidades/, regras/, indicadores/
├── arquitetura/       componentes/, integracoes/, decisoes/ (ADRs)
├── padroes/  operacao/  codigo/  notas/
└── historico/         uma nota por spec mergeada, ligada ao que ela mudou
```

- **Read-only regions** join the same graph: the personas (`personas/`), the factory's external KBs
  (`kbs_externas`, as `kb:<nome>/...`) and the target repository's documentation read from the base branch
  (`README`, `CLAUDE.md`, `AGENTS.md`, `docs/`, `adr/`...), as `repo:...`.
- **Relations:** `parte_de`, `depende_de`, `usa`, `aplica_se_a`, `implementada_em`, `decidida_em`, `substitui`,
  `contradiz`, `testada_por`, `exemplo_de`, `mudou_em`, `responsavel`. Other `[[links]]` count as `menciona`.
- **Queries:** BM25 search weighted by centrality, neighbors up to 3 hops, shortest path between two nodes
  and a context pack with a token limit.
- **Life cycle:** on the first demand with an empty brain, the Supervisor is instructed to build it; the PR
  reviewer checks that a new rule became a note; the merge writes `historico/<spec>.md` and links to it, with `mudou_em`,
  every node whose sources the spec touched. The note lists the commit of each task, the PR and the merge commit.
- **Curation:** the Librarian (built-in base agent `bibliotecaria`, with the `cerebro-curar` and
  `cerebro-mapear-codigo` abilities) builds and maintains the brain; without her, curation falls to the Supervisor.
- **Graphify (optional):** with [Graphify](https://github.com/graphify-labs/graphify) installed
  (`uv tool install graphifyy`), `dark-factory cerebro mapear-codigo` creates one note per module of the target, with
  what it defines and what it depends on. Only the `--code-only` mode is used: local AST, no LLM.
- **Older factories:** `adr/`, `notes/` and `knowledgebase/` migrate into the brain on their own at the next `serve`.

```bash
dark-factory cerebro buscar "frete grátis"
dark-factory cerebro ver negocio/regras/frete-gratis
dark-factory cerebro caminho frete-gratis codigo/loja-frete
dark-factory cerebro lint            # sai com 1 se houver link quebrado ou vocabulário inválido
dark-factory cerebro promover padroes/nomes --para ~/kbs/empresa   # leva a nota para uma KB comum
```

## Persona tools (factory MCP)

Each session gets the factory MCP with its own token. The tools respect the hierarchy: only the boss
delegates, integrates and sends work back, and only the person responsible for the task reports completion.

| Group | Tools |
|---|---|
| Team | `ver_minha_equipe`, `mandar_mensagem`, `criar_persona`, `designar_habilidades` |
| Specs and tasks | `criar_spec`, `ver_spec`, `criar_tarefa`, `ver_tarefa`, `delegar_tarefa` |
| Execution | `iniciar_tarefa`, `reportar_conclusao`, `bloquear_tarefa`, `desbloquear_tarefa`, `devolver_tarefa` |
| Git | `integrar_tarefa`, `concluir_integracao` (after resolving a conflict), `concluir_sincronizacao` (after resolving the conflict with the base) |
| Review | `revisar_pr` |
| Brain | `cerebro_buscar`, `cerebro_ler`, `cerebro_vizinhos`, `cerebro_caminho`, `cerebro_contexto`, `cerebro_registrar`, `cerebro_ligar`, `cerebro_lacunas`, `cerebro_mapear_codigo` |
| Knowledge | `registrar_aprendizado` (personal memory, by section), `reescrever_memoria`, `escrever_nota`, `escrever_adr` (shortcuts to the brain), `registrar_handoff` |
| Team (bosses) | `ajustar_personalidade`, `dispensar_persona` |

When a rule blocks an action, the persona gets the reason (for example, "Diego não é seu subordinado
direto", i.e. Diego is not your direct subordinate) and corrects course.

## Manage from your Claude Code or Cursor

The [`integracoes/`](integracoes/) folder has what your Claude Code or Cursor needs to manage the
factory by conversation:

- **4 skills**, in the `SKILL.md` format both clients read:
  - `dark-factory-operar`: overview, demands, talking to personas, pausing and resuming;
  - `dark-factory-equipe`: personas and base agents;
  - `dark-factory-configurar`: installing, creating a factory, gate, sandbox and cap;
  - `dark-factory-diagnosticar`: stuck persona, failing gate, conflicts.
- **8 commands:** `/df-iniciar`, `/df-status`, `/df-demanda`, `/df-equipe`, `/df-falar`, `/df-pausar`,
  `/df-retomar` and `/df-diagnostico`. There is one version per client: with frontmatter and `$ARGUMENTS` in Claude Code, and in
  plain Markdown in Cursor.

One command installs everything and registers the admin MCP:

```bash
dark-factory conectar claude            # skills e commands em ~/.claude, MCP no escopo de usuário
dark-factory conectar cursor            # skills e commands em ~/.cursor, MCP em ~/.cursor/mcp.json
dark-factory conectar claude --projeto . --porta 7801   # só neste projeto, fábrica em outra porta
```

Restart the client, start the factory (`dark-factory serve`) and try `/df-status`. If the MCP is not
connected or the factory is down, the skills use the CLI (`dark-factory status`, `demanda`...).

## Manage by conversation (admin MCP)

Manage factories, personas, agents and demands by talking to your Claude Code:

```bash
dark-factory chat --admin       # abre o Claude Code já conectado ao MCP de administração
```

Or register the MCP once and use it in any session:

```bash
dark-factory admin-token        # imprime o comando `claude mcp add --transport http dark-factory-admin ...`
```

With the MCP registered, just ask for something like: *"create a QA persona named Lia under the Supervisor, on
Haiku, with the tdd-specialist agent"*.

Available tools:

- Factories: `admin_listar_fabricas`, `admin_criar_fabrica` (with `modelo`), `admin_aplicar_modelo`
- Personas: `admin_listar_personas`, `admin_criar_persona`, `admin_editar_persona`, `admin_desativar_persona`
- Base agents: `admin_listar_agentes`, `admin_ver_agente`, `admin_editar_agente`, `admin_associar_agente`
- Monitoring: `admin_status`, `admin_quadro`, `admin_ver_spec`, `admin_lineage_spec`, `admin_metricas`, `admin_relatorio`, `admin_falar_com_persona`
- Operations: `registrar_demanda`, `admin_pausar`, `admin_retomar`, `admin_retomar_persona`, `admin_aprovar_spec`
- Brain: `admin_cerebro_buscar`, `admin_cerebro_ler`, `admin_cerebro_contexto`, `admin_cerebro_lacunas`, `admin_cerebro_registrar`

## Factory configuration

The configuration lives in the frontmatter of `FACTORY.md`, at the root of the factory:

```yaml
nome: Alfa
repo_alvo: git@github.com:voce/seu-app.git
branch_base: main
host: auto                 # auto | github | azure_devops | local
supervisor: <uuid>
revisor_pr: <uuid>
catalogos_agentes:
  - { provedor: claude, caminho: ~/.claude/agents }
compactacao_pct: 80        # % da janela que dispara o handoff e a renovação
paralelismo_max: 6         # sessões trabalhando ao mesmo tempo
teto_gasto_usd: 20         # pausa ao atingir; null = sem teto
teto_por_spec_usd: 5       # opcional: a spec que atinge para sozinha; as outras seguem
precos_usd_por_mtok:       # opcional: US$ por milhão de tokens, para modelos sem preço embutido (valores ilustrativos)
  composer-2.5: { entrada: 1.25, saida: 10, cache: 0.125 }
mcps_disponiveis:          # catálogo que os chefes podem designar
  context7: { type: http, url: https://mcp.context7.com/mcp }
skills_disponiveis: [python, tdd, sql]   # vazio = livres (as habilidades embutidas cerebro-* valem sempre)
kbs_externas: [~/kbs/empresa]            # KBs comuns, lidas no cérebro como kb:<nome>/... (só leitura)
limite_memoria_linhas: 200               # acima disso, a persona consolida a memória no handoff
ociosidade_max_h: 4                      # sem tarefa por esse tempo, o chefe é avisado (null desliga)
gates:                     # opcional, mas recomendado
  comando: uv run pytest -q
  timeout_s: 600
  integracao: true         # antes de cada commit de tarefa
  merge: true              # depois da sincronização com a base, antes do PR e do merge
  ambiente: [DATABASE_URL] # opcional: variáveis a mais que o gate recebe (o resto fica de fora)
aprovacao: automatica      # automatica | dono | host (quem decide o merge depois do revisor)
qa: <uuid>                 # opcional: persona que aprova ou reprova a spec antes do PR
comando_qa: uv run python -m app --smoke   # opcional: smoke na integração antes do PR
isolamento: regras         # nenhum | regras | sandbox (ver docs/ISOLATION.md)
sandbox:
  negar: [dark-factory, sudo, git push, git rebase, git worktree]   # comandos de shell negados às personas
  leitura_negada: [~/clientes]   # caminhos extras que nenhuma persona lê (além de ~/.ssh, ~/.aws, .env...)
timeout_turno_s: 1800      # turno acima disso recebe pedido de status; o dobro sem resposta trava a persona
retries_provedor: [10, 60, 300]   # espera (s) antes de cada retomada quando o provedor cai
notificacoes:              # opcional; a URL vem da variável de ambiente, nunca do arquivo
  - {tipo: slack, url_env: DF_SLACK_URL}
  - {tipo: ntfy, url_env: DF_NTFY_URL, eventos: [persona_travada, teto_100, spec_aguardando_dono]}
```

**Notifications.** Destinations `slack`, `discord`, `teams` (Workflows webhook), `ntfy` and `webhook` (generic
JSON). Events: `persona_travada`, `gate_falhou_3x` (same task), `teto_80` and `teto_100` (factory
spending), `teto_spec`, `spec_aguardando_dono`, `pr_aberto` and `spec_mergeada`; without `eventos`, the destination gets
all of them. Sending happens in the background, with a 5 s timeout: a destination that is down only produces a log entry.
`dark-factory notificar-teste` sends a sample notice to each destination. On the **Fábrica** screen, **Avisos no
navegador** (browser notices) turns on the same notices as browser notifications.

The gate is read from the **committed** version of `FACTORY.md`, so that no persona can swap the command through the shell.
Edit it with the CLI, the admin MCP or by hand followed by a commit; `doctor` warns when there is an uncommitted
change and when there is no gate.

`DARK_FACTORY_HOME` (default `~/.dark_factory`) holds the registry of the factories on this machine and the admin MCP
token.

## Layout of a factory

```
alfa/
├── FACTORY.md                               configuração
├── personas/<uuid>-<nome>/
│   ├── PERSONA.md                           quem é, função, personalidade, provedor, modelo, chefe, skills
│   ├── MEMORIA.md                           memória pessoal (projeto, preferências, aprendizados, erros)
│   └── TAREFAS.md                           histórico do que já fez
├── agentes/                                 agentes-base (.md)
├── specs/spec-001-<titulo>/
│   ├── SPEC.md
│   └── tarefas/{todo,doing,block,done}/T-01-<titulo>.md
├── cerebro/                                 o cérebro do projeto (MAPA.md, negocio/, arquitetura/, ...)
├── demandas/{entrada,aceitas}/
│
├── repo/                    clone bare do repositório alvo        ┐
├── worktrees/<persona>/<spec>/  um worktree por persona e spec    │ fora do git
└── .runtime/                caixas de mensagens, sessões (com o   │ da fábrica
                             estado.json de cada uma), traces,     │
                             logs dos gates e PRs locais           ┘
```

Every state change becomes a commit in the factory's git (`SPEC-001/T-01: iniciada por Diego`,
`persona: contrata Caio`...), so the team's entire history can be audited with `git log`.

## Providers and PR hosts

**Session providers**

| Provider | How it runs | Context and cost |
|---|---|---|
| **Claude Code** | Long-lived process in headless mode (`stream-json` over stdin), resumable with `--resume` | Window measured every turn; automatic renewal through a handoff; cost in US$ reported by Claude Code itself |
| **Cursor** | One `agent -p` process per turn, with `--resume` | Cursor manages its own window; cost US$ 0 (subscription) or estimated through `precos_usd_por_mtok` |
| **OpenCode** | One `opencode run --format json` process per turn, with `--session`; model in the `provedor/modelo` format | Window measured at every step; cost in US$ reported by OpenCode |

**PR hosts** (`host: auto` picks based on the target's remote)

| Host | How |
|---|---|
| GitHub | `gh pr create` and `gh pr merge`. Since GitHub does not let you approve your own PR, the agent's review becomes a comment. |
| Azure DevOps | `az repos pr`. Branch policies can leave the spec in `aguardando_politica` (waiting for policy). |
| Local | No remote: the PR is a record in `.runtime/prs/` and the merge is a fast-forward of the base branch. |

## Security

- Everything listens only on `127.0.0.1`.
- Each session gets its own token for the factory MCP, revoked when the session ends. The admin
  MCP uses a separate token, stored with `0600` permissions and compared in constant time.
- Personas run with broad permissions, without asking for confirmation for each command, which is what lets them
  work unsupervised. **Use it on repositories and machines you trust** and set a spending cap.
- Denied commands: the `sandbox` section of `FACTORY.md` lists shell commands that no persona runs.
  The default is `dark-factory`, `sudo`, `git push`, `git rebase` and `git worktree`: the remote git and the worktrees
  belong to the orchestrator. Claude gets the list as `deny` permission rules (they apply even without asking for
  confirmation) and Cursor as `Shell(...)` in `.cursor/cli.json`. Like the gate, the list is read from the committed
  version.
- Inside a persona session (`DARK_FACTORY_PERSONA` in the environment), the CLI refuses `serve`, `init`,
  `stop` and `factory new`.
- `iniciar_tarefa` does not delete work: if the executor's worktree has files or commits not yet
  integrated, the call is refused with the list, and the persona chooses `manter` (keep) or `descartar` (discard).
- Content shown in the UI is always escaped, including titles and messages coming from the agents.

## Known limitations

- **Alpha status:** the API, the file format and the CLI may still change.
- **Systems:** Linux (including WSL) and macOS. CI runs Linux on every PR and macOS weekly. On Windows, use WSL.
- **Isolation:** at the `regras` (rules) level (the default), file tools are confined to the persona's folder,
  but a shell command can still read outside it by another route. The `sandbox` level closes that with the
  operating system's sandbox; at that level, Cursor still stays at `regras`. The network is not isolated. Details in
  [docs/ISOLATION.md](docs/ISOLATION.md).
- **CLI versions:** the stream format changes between versions. `dark-factory verificar-provedores` runs a
  minimal real turn on each installed CLI (a few cents), resumes the session and checks text, usage,
  `session_id` and cost. The version that passes is recorded in `~/.dark_factory/provedores.json`, and `doctor`
  warns when the installed one is different.
- **Skills** per persona are declarative: they go into its context, without activating real Claude Code skills.
- **Assigned MCPs** take effect from the subordinate's next session; the session in progress is not restarted.
- **Cursor:** MCP tool calls do not show up in the persona's chat, because the CLI does not emit them in the
  stream.

## Development

To contribute, see [`CONTRIBUTING.md`](CONTRIBUTING.md): setup, gates, conventions and the real smoke test.
The architecture fits on one page in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and
[`docs/NEW_PROVIDER.md`](docs/NEW_PROVIDER.md) shows how to add a provider. Security issues go
through the private reporting described in [`SECURITY.md`](SECURITY.md).

```bash
uv sync
uv run pytest -q                 # unitários, integração e E2E
uv run ruff check src tests
uv run mypy                      # strict
```

The same trio runs on GitHub Actions on every push and PR (`.github/workflows/ci.yml`). Each layer runs
on its own with `uv run pytest -m unit`, `-m integration` or `-m e2e`. [`tests/README.md`](tests/README.md)
explains how the suite is organized, the helpers and how to write a new test.

The E2E tests use a scripted `FakeAdapter`, which also simulates hung turns and providers that go down,
and walk through the whole flow against real git repositories in temporary folders, without spending tokens. The
continuous-use one goes through two specs in a row, external commits on the base, parallel tasks, a gate that
fails, a stuck turn and a factory restart.

```
src/dark_factory/
├── domain/        modelos e máquinas de estado
├── store/         estado em .md + frontmatter, registro de fábricas
├── git_svc/       clone bare, worktrees, integração com squash
├── catalog/       agentes-base
├── prompting/     composição do contexto de cada sessão
├── providers/     adaptadores Claude, Cursor e Fake
├── mcp_server/    MCP da fábrica (ferramentas das personas)
├── orchestrator/  sessões, watchdog, retomada, caixas de mensagens, agendador, freios, fluxo da spec
├── quality/       gates determinísticos
├── host_svc/      GitHub, Azure DevOps e local
├── telemetry/     traces, tokens e custo
├── admin/         criação de fábricas, MCP de administração, panorama, conectar clientes
├── api/           REST + SSE
├── ui/            interface web (HTML, CSS e JS, sem build)
└── cli.py         comando dark-factory

integracoes/       skills e commands para o Claude Code e o Cursor (instalados por `dark-factory conectar`)
```

Contributions are welcome: open an issue or a PR.

### Publishing a release

A `v*` tag triggers the [`release.yml`](.github/workflows/release.yml) pipeline: it runs the gates, builds the package,
checks that it installs, publishes to TestPyPI and, after approval in the GitHub `pypi` environment, to PyPI. Publishing
uses Trusted Publishing (OIDC), with no stored token. The version history is in
[`CHANGELOG.md`](CHANGELOG.md).

## License

[MIT](LICENSE) © 2026 Diego Ferrarini. Use, modify and redistribute freely.
