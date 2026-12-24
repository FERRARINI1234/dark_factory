# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/FERRARINI1234/dark_factory/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/FERRARINI1234/dark_factory/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/FERRARINI1234/dark_factory/releases/tag/v0.3.0
[0.2.0]: https://github.com/FERRARINI1234/dark_factory/tree/7476fd5
[0.1.0]: https://github.com/FERRARINI1234/dark_factory/tree/7643ca6
