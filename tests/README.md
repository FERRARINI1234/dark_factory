# dark_factory tests

The suite does not call any LLM and does not need the network. Agents are `FakeAdapter` scripts. Git, worktrees,
checks, the HTTP server and MCP are the real ones, running in temporary directories.

## How the suite is organized

| Folder | What it tests | Rule |
|---|---|---|
| `unit/` | One piece at a time: state rules, store, catalog, translation of the providers' streams, CLI arguments | No network, no orchestrator and no subprocess other than the factory's own git. Runs in under 1 s |
| `integration/` | Real pieces together: git and worktrees, checks, processes, CLI, API, MCP, the 0.6 migration, orchestrator with scripted agents | The LLM is always the `FakeAdapter`; everything else is production code |
| `e2e/` | The whole cycle, from request to merge, with several specs, failures and a restart | Production orchestrator, spec flow and local host |
| `support/` | Shared builders, test doubles and helpers | A `test_*.py` never imports from another `test_*.py` |
| `fixtures/streams/` | Recorded `claude`, `opencode` and `antigravity` (ACP) streams | Used by the adapters' translation tests |
| `fixtures/factory_v06/` | A factory in the 0.6 format (Portuguese names) | Used by the migration tests; the only place, with `store/migration.py`, where the old names live |

Files in `unit/` and `integration/` are named after the part of the code they test (`test_providers_claude.py`,
`test_api.py`, `test_cli.py`...), and each one starts with a docstring describing what it covers.

`unit/test_english_only.py` fails if a tracked file outside the migration and its fixture has Portuguese words from
the old names.

## How to run

```bash
uv run pytest -q                  # everything
uv run pytest -q tests/unit       # one layer, by folder...
uv run pytest -q -m unit          # ...or by marker
uv run pytest -q -m "not e2e"     # everything but end to end
uv run pytest -q -k sync          # by name

uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy   # the other CI checks
```

Markers (registered in `pyproject.toml`, with `--strict-markers`):

- `unit`, `integration` and `e2e` are applied by folder; no need to annotate.
- `posix` marks tests that use signals and process groups. Outside POSIX systems these tests are skipped,
  with the reason. The process check uses `psutil` and runs on Linux and macOS (CI runs on both).

## Main fixtures and helpers

Fixtures in `conftest.py`:

| Fixture | What it provides | When to use it |
|---|---|---|
| `home` (autouse) | `DARK_FACTORY_HOME` and `HOME` in a temporary directory and `DARK_FACTORY_AGENT` removed | Always active. Request it by name only to read the path (e.g. the admin token, or the `.claude`/`.cursor` folders `connect` writes to) |
| `remote_repo` | A bare repository for this test only, with `pyproject.toml` and `app.py` on main | Target repository of a factory, or merge destination |
| `factory` | `FactoryStore` with the default team, without cloning the target | Store, CLI, watchdog: anything that does not create a worktree |
| `cloned_factory` | The `factory` with the target already cloned | Anything that starts or integrates a task |
| `bench` | The `Bench` (below) | Spec flow rules called in sequence |
| `build_scene` | A function that builds a `Scene` and stops the orchestrator at the end of the test | Orchestrator with scripted agents |

The **default team** (`support/team.py`) has Sofia (Supervisor), Diego (dev) and Otto (Reviewer), with their
UUIDs in `SOFIA`, `DIEGO` and `OTTO`. For one more agent, use `RAFA` and `agent(...)`.

**`FakeAdapter` and `Scene`** (`support/orchestration.py`): the production orchestrator with one `FakeAdapter` per
session. Each agent gets a script `async (orch, me, msg) -> events`, which can call `orch.tools` the way an agent
would. Ready to use: `silent`, `answers_ok` and `echo`. With `flow=real_flow`, the scene opens a PR and merges.
`request(orch, text)` hands a request to the Supervisor and `message_to(orch, uuid, text)` sends a message.

- `await scene.wait_quiet()`: all sessions have stopped and the inboxes are empty.
- `await scene.wait_idle()`: nothing is running, even with messages in the inbox. Use it to assert that something
  did *not* happen (factory paused, agent stuck).
- `await scene.until(lambda: ...)`: waits for a condition, with a deadline.
- `scene.sessions["Diego"]`: the adapters created for the agent, with what each one received (`received`).
- If a script raises an exception, the test fails right away with `ScriptFailed` and shows the cause, instead of
  waiting for the timeout.

**`Bench`** (`support/bench.py`): tools and the real spec flow without an orchestrator. The test plays the role of
the agents, one step at a time: `b.spec(...)`, `b.task(...)`, `await b.run(...)` (Diego commits, Sofia
integrates), `b.external_commit(...)`, `b.remote_log()`. Use the Bench for integration, checks, sync and PRs.
To find out who wakes up whom, use the `Scene`.

Other helpers:

- `support/git.py`: `git`, `commit_all`, `commit_everything`, `external_commit`, `log_main`, `file_on_main` and
  `work_folder`, which extracts the worktree from the `start_task` answer.
- `support/server.py`: `running_server(asgi)` starts a real uvicorn on port 0;
  `call_tool(url, tool, ...)` talks MCP to it.
- `support/session.py`: `session_spec(tmp_path)` creates a minimal session for testing adapters, and `fake_cli`
  creates an executable that prints NDJSON.
- `support/doubles.py`: `InMemoryMail`, `NullFlow` and `FakeHost`.
- `support/knowledge.py`: `note(root, id, ...)` writes a knowledge note.
- `support/projects.py`: `target_repo`, `factory_quickstart` and `without_provider_clis`.

## How to write a new test

1. Pick the layer based on what the test touches and put the test in the file for the part of the code under test
   (or create `test_<part>.py`, with a one-line docstring).
2. Give the test a name that states the behavior: `test_<subject>_<what happens>`. One behavior per test; a short
   docstring when the name is not enough (the why, the script of a scenario).
3. Build the scenario with the fixtures and `support/`. If a helper serves more than one file, it goes into
   `support/`, never inside another `test_*.py`.
4. No `sleep` for waiting: use `scene.until`, `scene.wait_quiet` or `scene.wait_idle`. A flaky test
   is fixed by isolating the cause, never with a retry.
5. Run the test and watch it fail for the right reason before writing the code.

Example: an agent that replies in the chat.

```python
from dark_factory.domain.models import Agent
from dark_factory.orchestrator.runtime import Orchestrator
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.orchestration import BuildScene, message_to
from tests.support.team import DIEGO


async def test_agent_answers_a_chat_message(factory: FactoryStore, build_scene: BuildScene) -> None:
    async def diego(orch: Orchestrator, me: Agent, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("text", {"text": "got it"})]

    scene = build_scene(factory, {"Diego": diego})
    message_to(scene.orch, DIEGO, "start with the parser")
    await scene.wait_quiet()

    assert "start with the parser" in scene.sessions["Diego"][0].received[0]
    assert scene.orch.supervisor.conversation(DIEGO)[-1]["text"] == "got it"
```
