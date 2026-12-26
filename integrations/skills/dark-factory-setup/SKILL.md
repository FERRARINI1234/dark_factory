---
name: dark-factory-setup
description: Installs, creates, configures, starts and stops Dark Factory factories. Covers the checks (test command), the budget, denied shell commands (sandbox), parallelism, role catalogs, available MCPs and skills, connecting Claude Code or Cursor, and the doctor. Use when the user wants to start using Dark Factory, create a factory for a repository, or change a factory's configuration.
---

# Set up Dark Factory

## Install and connect (once per machine)

```bash
uv tool install dark-factory-cli   # PyPI; or the GitHub main branch: uv tool install git+https://github.com/FERRARINI1234/dark-factory.git
dark-factory init
dark-factory doctor          # checks git, claude, agent (Cursor), gh and az
dark-factory connect claude  # or: dark-factory connect cursor
```

`connect` does two things:
- installs these skills and the `/df-*` commands;
- registers the `dark-factory-admin` MCP, which points to `http://127.0.0.1:7800/admin/<token>`.

For a factory served on another port, use `--port`. After connecting, restart Claude Code or Cursor.

## First factory from the chat

When the user wants to get started and has no factory yet (or runs `/df-start`):

1. `dark-factory quickstart --detect --json` shows, without creating anything, the detected test commands, the
   installed CLIs, the team templates with a description of each, the suggested LLM models, whether the system
   sandbox is available, the factories that already exist and the recommended defaults.
2. Ask one thing at a time (repository, name and folder, team template, test command, budget, isolation,
   sample request), always offering the detected default as the recommendation.
3. Show the summary, ask for the go-ahead and run the non-interactive mode, with one option per answer:
   `dark-factory quickstart --repo R --name N --folder F --team feature --checks "..." --budget 20
   --isolation rules --connect none --sample-request`. Anything left out uses the detected default.
4. Start it with `dark-factory serve -f <folder>` and confirm with `/df-status`.

In the terminal, `dark-factory quickstart` asks the same questions; with `--yes`, it accepts the defaults.

## Create a factory

```bash
dark-factory factory new ~/factories/alpha --name Alpha --repo <url-or-path> \
  --catalog claude:~/.claude/agents --checks "uv run pytest -q" --budget 20
dark-factory serve -f alpha      # keep it running; the UI is at http://127.0.0.1:7800
dark-factory stop -f alpha       # stops serve and ends the sessions
```

`dark-factory factory teams` lists the team templates you can pass with `--team`.

From the MCP: `admin_create_factory(folder, name, target_repo, base_branch, model)`. `serve` still runs from the
terminal.

Always recommend `--checks` with the target's test suite: it is what keeps broken code out.

## Change the configuration

The configuration lives in the front matter of `FACTORY.md`, at the root of the factory:

| Field | What it does |
|---|---|
| `checks.command`, `timeout_s`, `integration`, `merge` | Command that must pass before each task commit and before the PR and the merge |
| `budget_usd` | Pauses the factory when reached; `null` = no budget |
| `max_parallel` | Sessions working at the same time |
| `sandbox.deny` | Shell commands no agent may run |
| `turn_timeout_s`, `provider_retries` | Turn watchdog, and how long to wait before resuming when the provider goes down |
| `available_mcps`, `available_skills` | What managers can assign to agents |
| `role_catalogs` | Folders of roles |
| `host` | `auto`, `github`, `azure_devops` or `local`: where the PRs go |

**Checks and sandbox are read from the committed version.** After editing `FACTORY.md`, commit it in the
factory's git (`git -C <factory-folder> commit -m "config: ..." FACTORY.md`) and restart `serve`
(`dark-factory stop`, then `serve`). `doctor` warns about uncommitted changes and missing checks.

## What is lost when it shuts down

Nothing. Specs, tasks, agents, memories, ADRs and notes are `.md` files committed to the factory's git, and the
code lives in the worktrees and the target repository. Interrupted turns resume on the next `serve`, with each
agent's list of pending items. Only a provider response that was in flight does not survive.
