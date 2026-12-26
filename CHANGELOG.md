# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.8.2] - 2026-12-26

### Changed
- The product is named **Dark Factory** in the UI, the dashboard, the `serve` banner and the PRs it opens; the
  package, the command and the repository keep their names. The README opens with a banner, shows the flow and the
  hierarchy as images (they also render on PyPI, unlike the Mermaid diagrams) and has screenshots of a real run.
- Every other label says **Dark Factory** too: the notices agents receive (`[Dark Factory] ...`), the commit author,
  the CLI help, the dashboard title, the agents' rules, the admin MCP and the Claude Code and Cursor commands and skills.
  Internal ids (the `dark_factory` sender in message files, the module and the package) stay as they are.
- The repository moved to `FERRARINI1234/dark-factory`; every link points there (GitHub redirects the old one).

### Fixed
- A Claude Code manager could not read the integration worktree at the `rules` and `sandbox` levels, so every
  conflict on the sync with the base got stuck: Claude Code ignores an additional directory that does not exist
  when the session starts, and the first spec's integration worktree only appears later. The folder now exists
  before any session opens.

## [0.8.1] - 2026-12-26

### Fixed
- Package metadata for the first PyPI release: the package is `dark-factory-cli` (PyPI refuses `dark-factory`,
  too close to an existing project; the command stays `dark-factory`), the description lists all four providers,
  and the README links point to GitHub, so they work on the PyPI page.

## [0.8.0] - 2026-12-26

### Added
- **Antigravity provider** (`provider: antigravity`, CLI `agy`, Gemini models), over the Agent Client Protocol
  (`agy acp`): the factory's MCPs and the composed context per session, the model per session, resume with
  `session/load`, tokens and context window per turn, cost estimated from `prices_usd_per_mtok`. The factory
  answers its permission requests and refuses the denied commands. Its file tools ignore rules, so from the
  `rules` level it runs in the system sandbox; `serve` refuses to start without it, and `doctor` says why.
  `doctor`, `check-providers`, the quickstart and the panel know it.

### Fixed
- A request with an unknown priority is refused: the CLI lists `low`, `normal` and `high`, the API answers 422
  and the admin MCP returns the error.
- The specs' integration worktrees (`worktrees/integration/`), which the factory hands to QA, the PR reviewer and
  whoever resolves a conflict, were denied to every agent by the isolation boundary. Now every agent reads them,
  and managers (agents with reports), QA and the PR reviewer also write there.
- New factory MCP tool `task_diff`: the reviewer (or the assignee) sees what the assignee's branch adds to the
  spec branch, plus what was left uncommitted. Reviews no longer depend on git in a shell, which the `sandbox`
  level does not allow for another agent's branch.
- A task whose work is not in the repository (a knowledge map, an analysis) no longer stalls its spec: the
  reviewer ends it with `integrate_task(without_changes=true)`, done without a commit (`without_changes: true`
  in the task). It is refused when the assignee's worktree has changes, so no work is lost.
- At the `sandbox` level, git works in the agent's worktree: the system sandbox lets git read and write the
  factory's shared clone (`repo/`), where a worktree keeps its objects, refs and index. Before, no agent could
  commit inside the sandbox. The file tools still cannot read `repo/`.
- A PR the host squashed or rebased on merge keeps its history: the merge commit comes from the host (GitHub
  `mergeCommit`, Azure DevOps `lastMergeCommit`), and the trace, the history API (`trace.squashed`), the UI and
  the knowledge note say that the task commits are kept in the PR.
- `dark-factory migrate` reports an old per-project install (`connect --project`) in the target repository and
  the command that replaces it.

## [0.7.0] - 2026-12-25

### Changed
- **Breaking:** everything is in English with simple business names: code, file format, CLI, MCP tools, API,
  UI, skills and commands. The glossary: factory, agent (was persona), role (was base agent), manager and
  reports, request (was demand), spec, task, checks (was gate), Reviewer, owner approval, budget (was cap),
  board, history and trace (was lineage), report, runs, team, knowledge (was brain), Librarian, pause and
  resume. The old command names, flags, API routes, MCP tools and fields are gone, with no aliases.
- A 0.6 factory migrates automatically when it is opened (folders, files, front matter, knowledge links and
  relations, `.runtime` files and the old Claude Code and Cursor skills and commands), with the commit
  `migrate to 0.7 format`; `dark-factory migrate [--factory] [--dry-run]` does it by hand. The factory
  repository must have no uncommitted changes.
- Task status `block` is now `blocked` (also the folder `tasks/blocked/`).
- `README.pt-BR.md` and `tests/README.pt-BR.md` were removed; the documentation is in English only.
- Delivery report counts every pull request opening (a new PR, or the same one reopened after being closed) and
  every close without merge; going back to review with the same PR open is not a new opening.
- Delivery report takes the requester's time zone (`tz`, an IANA name; the UI sends the browser's) for
  date-only bounds and for weeks, instead of the server's.
- Exporting the report checks the response first: an error is shown on the page instead of being saved as the
  file.
- The history note of a merged spec (`knowledge/history/<spec>.md`) lists the commit of each task, the PR and
  the merge commit, so an agent can find where something was done.
- The spec's History page opens with a **Trace**: the spec, its pull request and, for each task, the commit
  that implemented it, with links. The full commit list, superseded attempts included, moves to a collapsed
  "All commits" section. `GET /api/specs/{id}/history` gains a `trace` field and `dark-factory spec history`
  prints the trace as a tree.
- Board: a task is stalled when neither the task nor its assignee shows activity past the limit (a turn in
  progress or a finished turn counts) and never while its checks run; long silent work no longer shows as
  stalled.

### Added
- Factory `language` (e.g. `en`, `pt-BR`): the agents write specs, tasks, commit messages, pull requests,
  knowledge notes and messages in it. New factories take it from the system locale
  (`quickstart --language`, `factory new --language`); migrated factories get `pt-BR`.
- Delivery report compares each number with the previous period of the same length (▲/▼ on the cards, a
  `previous` field in `GET /api/report` and a line in the Markdown export). "All" has no previous period.

## [0.6.0] - 2026-12-24

### Added
- Task board: a **Quadro** tab with all tasks of all open specs in four columns, live, with the time in the
  column, running gates and what is stalled (derived from the turn timeout and `ociosidade_max_h`, or a stuck
  owner), filters, swimlanes and a task drawer with its history and a chat button. Also `GET /api/quadro`,
  `dark-factory quadro` and the admin MCP tool `admin_quadro`.
- Spec lineage: a page per spec (`#/specs/SPEC-012/lineage`) with its numbers, its path from demand to merge,
  each task over time and the commits, including the replaced ones and why. Commits are recorded in the spec
  timeline as they happen (attempt, integration, rebase, merge), so the lineage survives the cleanup after the
  merge. Also `GET /api/specs/{id}/lineage`, `dark-factory spec lineage` and `admin_lineage_spec`.
- Delivery report: a **Relatório** tab with how much the factory delivered in a period (7, 30, 90 days or all
  time): specs delivered (by merge date) and opened, pull requests opened, merged and closed without merge,
  approval on the first review, median demand → merge, cost, pull requests per week, where the time of the specs
  goes and the delivered specs, each linked to its lineage. Exports to CSV and Markdown. Also
  `GET /api/relatorio` (`.csv`, `.md`), `dark-factory relatorio` and `admin_relatorio`.
- The header stays on one line on desktop and wraps on narrow screens instead of overflowing.
- New commits carry a `Factory-Spec` trailer next to `Factory-Task`.
- Gates publish a `gate_inicio` event when they start; a gate that breaks or is cancelled publishes
  `gate_abortado` (not counted as a failure) and a cancelled gate's process is killed instead of left running.

## [0.5.0] - 2026-12-24

### Added
- Process handling through `psutil` (Linux and macOS), retries for pending deliveries and a clear error for
  unknown recipients; CI runs on macOS too.
- Idle personas wait in `aguardando_ordens`; after `ociosidade_max_h` their superior is told and may dismiss them.
- Isolation without containers: levels `nenhum`, `regras` (CLI rules, the default) and `sandbox` (bubblewrap on
  Linux, Seatbelt on macOS). Worktrees moved to `worktrees/<persona>/<spec>`, so a persona no longer sees the
  others' work. See `docs/ISOLATION.md`.
- `dark-factory verificar-provedores`: contract check of each installed agent CLI; `doctor` warns when the
  installed version differs from the validated one.
- Metrics by persona, model and provider (tasks, returns, approval rate, cost and time per task) in the CLI,
  the API, the admin MCP and a new UI tab.
- Optional QA step before the PR, by a command, a QA persona or both.
- Team templates (`feature`, `bugfix`, `refatoracao`) for `factory new --modelo` and the admin MCP.
- Per-spec timeline (`status --spec X --linha`, a UI drawer, the history note in the brain).
- Notifications to Slack, Discord, Teams, ntfy or any webhook, plus browser notifications.
- Merge approval modes: `automatica` (default), `dono` (the owner approves in the UI, CLI or MCP) and `host`
  (the owner merges on GitHub or Azure DevOps and the factory follows).
- Per-spec spending cap: the spec that reaches it stops alone; `dark-factory spec liberar` raises it.
- `dark-factory quickstart` (interactive, `--sim`, or `--detectar --json` for IDE assistants) and the
  `/df-iniciar` command for Claude Code and Cursor.
- Contribution docs in English: `CONTRIBUTING.md`, `docs/ARCHITECTURE.md`, `docs/NEW_PROVIDER.md`,
  `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and PR templates.
- Release workflow with Trusted Publishing to TestPyPI and PyPI.
- OpenCode as a third provider (`opencode run --format json`), on a shared per-turn adapter base also used by
  Cursor; demoted to `regras` at the `sandbox` level, like Cursor.
- Demands from anywhere: `dark-factory demanda "<free text>"` picks the factory named in the text, the one of
  the current folder or the only one, and asks otherwise; `--novo-projeto` creates the repository (local,
  GitHub or Azure DevOps) and the factory first; a cited issue (`#12`, GitHub or Azure DevOps URL) goes into
  the demand, the PR closes it and the factory comments on it.
- `dark-factory painel`: a read-only page with every factory on the machine, what waits for the owner and the
  summed cost; `status --fabricas` shows the same in text.
- README in English, with the Portuguese version in `README.pt-BR.md`.

### Security
- Gates no longer inherit the factory's environment: they get an allowlist (PATH, HOME, locale, tool paths) plus
  the names in `gates.ambiente`, so a test cannot print tokens into the log that goes back to a persona.
- Issue numbers are validated as digits before they reach the PR body, `gh` or `az`.
- The turn message goes after `--` for Cursor and OpenCode.
- `serve` warns when a persona runs below the factory's isolation level (Cursor and OpenCode at `sandbox`).

### Fixed
- Azure DevOps: reading a PR's state ignored the JSON output, so `aprovacao: host` never saw a merge.
- A merge that fails on a git or host error is retried by the watchdog instead of leaving the spec stuck in
  `aprovada`; a spec held by a host policy finishes when the PR is merged on the host.
- PR review and QA decisions recheck the spec's status inside the lock, so a repeated call cannot create
  duplicate tasks or a second vote.
- The per-turn adapter reads stderr while the turn runs (a noisy CLI could hang it) and turns any failure into
  an error that ends the session, instead of leaving the persona marked busy.
- A message held by the budget no longer counts as urgent.

## [0.4.0] - 2026-12-24

### Added
- The factory's brain: Markdown notes with a taxonomy, an in-memory graph, BM25 search with centrality, and
  context packs for prompts.
- MCP tools to read and write the brain, lint and gap reports, a Librarian persona and an optional Graphify
  integration for the code region.
- Brain lifecycle: bootstrap, a history note at each merge and capture during review.
- Persona personality and personal memory in four sections.
- A Brain tab in the UI, CLI commands and admin tools.

## [0.3.0] - 2026-12-24

### Added
- Skills and `/df-*` commands to run the factory from Claude Code or Cursor (`dark-factory conectar`).
- Factory panorama in the admin MCP and in `dark-factory status`.
- The Team tab creates, edits, deactivates and reactivates personas.

### Fixed
- A paused factory no longer reopens a session that dropped, and `stop` only kills a real `serve` process.

## [0.2.0] - 2026-12-23

### Added
- Specs always start from the current base and are rebased before the PR and the merge.
- Deterministic gates on each task integration and before the merge.
- Turn watchdog, automatic resume when the provider drops, and the `travada` state.
- `doctor` checks CLI versions; real reliability smoke test.

## [0.1.0] - 2026-12-23

### Added
- First version: domain and state machines in Markdown files, a git service with worktrees (one task = one
  commit), the agent catalog, Claude, Cursor and fake adapters, the factory MCP, the orchestrator, the spec
  flow up to the merge with local, GitHub and Azure DevOps hosts, REST + SSE API, the browser UI, the CLI and
  the admin MCP.

[Unreleased]: https://github.com/FERRARINI1234/dark-factory/compare/v0.8.2...HEAD
[0.8.2]: https://github.com/FERRARINI1234/dark-factory/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/FERRARINI1234/dark-factory/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/FERRARINI1234/dark-factory/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/FERRARINI1234/dark-factory/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/FERRARINI1234/dark-factory/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/FERRARINI1234/dark-factory/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/FERRARINI1234/dark-factory/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/FERRARINI1234/dark-factory/releases/tag/v0.3.0
[0.2.0]: https://github.com/FERRARINI1234/dark-factory/tree/7476fd5
[0.1.0]: https://github.com/FERRARINI1234/dark-factory/tree/7643ca6
