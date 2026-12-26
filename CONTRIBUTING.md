# Contributing to Dark Factory

Thanks for your interest. Dark Factory is a small project and contributions of every size are welcome: a typo,
a test, a bug fix or a new provider.

## Setup

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and git. Docker is not used.

```bash
git clone https://github.com/FERRARINI1234/dark-factory.git
cd dark-factory
uv sync
uv run dark-factory --help
```

The test suite needs no LLM, no network and no API key: agents are scripted by the `FakeAdapter`, and git,
worktrees, checks, the HTTP server and the MCP servers are the real ones, in temporary folders.

## CI checks

Every change must pass the same four checks the CI runs (Linux on every PR, macOS weekly):

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy            # strict, covers src/ and tests/
uv run pytest -q       # about 40 s
```

`tests/README.md` explains how the suite is organized (unit, integration, e2e), the fixtures and the helpers.

## Conventions

- **One change per pull request.** A feature or a fix becomes one PR; inside it, one commit per slice, each
  slice passing the CI checks. Open the PR when the change is complete, not one PR per slice.
- **Semantic commit messages:** `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `ci:`.
- **Tests come with the change.** A bug fix brings the test that failed before it; a feature brings tests
  of its behavior, not of its internals.
- **Simplicity and SOLID.** Prefer small functions with one responsibility; a method name with "and" in it
  usually means it does two things. Cut scope that is not needed now.
- **State lives in files.** Agents, specs, tasks and the factory itself are Markdown with YAML front matter,
  versioned in the factory's own git. Do not add a database.
- **English, with simple business names.** Code, CLI, UI, prompts, skills and docs are in English and use the
  glossary: factory, agent, role, manager, request, spec, task, checks, Reviewer, owner, budget, board,
  history, report, knowledge. `tests/unit/test_english_only.py` fails on Portuguese words outside the 0.6
  migration (`store/migration.py` and its fixture). The agents' own work follows the factory's `language`.
- **No secrets in files.** Notification URLs and tokens come from environment variables.

## Running a real smoke test

The suite never spends money. When your change touches a provider adapter, the isolation rules or the prompt
composition, also run it against the real CLI (a few cents with a small model):

```bash
dark-factory check-providers                      # contract check of each installed CLI (two turns each)
dark-factory quickstart --repo /path/to/a/small/repo --yes --team bugfix --budget 1
dark-factory serve -f ~/factories/<name>
dark-factory request "Add a hello() function with a test" -f ~/factories/<name>
```

Watch it in the UI at http://127.0.0.1:7800 and stop with `dark-factory stop -f ~/factories/<name>`.

## Where to start

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): the modules and the life of a spec, on one page.
- [`docs/NEW_PROVIDER.md`](docs/NEW_PROVIDER.md): how to add a provider (a new agent CLI).
- [`docs/ISOLATION.md`](docs/ISOLATION.md): the isolation levels and what each one blocks.

Security issues: please follow [`SECURITY.md`](SECURITY.md) instead of opening a public issue.
