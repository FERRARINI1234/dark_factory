# Contributing to dark_factory

Thanks for your interest. dark_factory is a small project and contributions of every size are welcome: a typo,
a test, a bug fix or a new provider.

## Setup

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and git. Docker is not used.

```bash
git clone https://github.com/FERRARINI1234/dark_factory.git
cd dark_factory
uv sync
uv run dark-factory --help
```

The test suite needs no LLM, no network and no API key: personas are scripted by the `FakeAdapter`, and git,
worktrees, gates, the HTTP server and the MCP servers are the real ones, in temporary folders.

## The gates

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
  slice passing the gates. Open the PR when the change is complete, not one PR per slice.
- **Semantic commit messages:** `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `ci:`.
- **Tests come with the change.** A bug fix brings the test that failed before it; a feature brings tests
  of its behavior, not of its internals.
- **Simplicity and SOLID.** Prefer small functions with one responsibility; a method name with "and" in it
  usually means it does two things. Cut scope that is not needed now.
- **State lives in files.** Personas, specs, tasks and the factory itself are Markdown with YAML front matter,
  versioned in the factory's own git. Do not add a database.
- **Language.** The code, the CLI and the UI are in Portuguese today; English translation is planned as its
  own spec. Keep new identifiers consistent with the module you are changing.
- **No secrets in files.** Notification URLs and tokens come from environment variables.

## Running a real smoke test

The suite never spends money. When your change touches a provider adapter, the isolation rules or the prompt
composition, also run it against the real CLI (a few cents with a small model):

```bash
dark-factory verificar-provedores                 # contract check of each installed CLI (two turns each)
dark-factory quickstart --repo /path/to/a/small/repo --sim --modelo bugfix --teto 1
dark-factory serve -f ~/fabricas/<name>
dark-factory demanda "Add a hello() function with a test" -f ~/fabricas/<name>
```

Watch it in the UI at http://127.0.0.1:7800 and stop with `dark-factory stop -f ~/fabricas/<name>`.

## Where to start

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): the modules and the life of a spec, on one page.
- [`docs/NEW_PROVIDER.md`](docs/NEW_PROVIDER.md): how to add a provider (a new agent CLI).
- [`docs/ISOLATION.md`](docs/ISOLATION.md): the isolation levels and what each one blocks.

Security issues: please follow [`SECURITY.md`](SECURITY.md) instead of opening a public issue.
