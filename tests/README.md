# dark_factory tests

[Português](README.pt-BR.md) · **English**

The suite does not call any LLM and does not need the network. Personas are `FakeAdapter` scripts. Git, worktrees,
gates, the HTTP server and MCP are the real ones, running in temporary directories.

## How the suite is organized

| Folder | What it tests | Rule |
|---|---|---|
| `unit/` | One piece at a time: state rules, store, catalog, translation of the providers' streams, CLI arguments | No network, no orchestrator and no subprocess other than the factory's own git. Runs in under 1 s |
| `integration/` | Real pieces together: git and worktrees, gates, processes, CLI, API, MCP, orchestrator with scripted personas | The LLM is always the `FakeAdapter`; everything else is production code |
| `e2e/` | The whole cycle, from demand to merge, with several specs, failures and a restart | Production orchestrator, spec flow and local host |
| `support/` | Shared builders, test doubles and helpers | A `test_*.py` never imports from another `test_*.py` |
| `fixtures/streams/` | Recorded `claude` streams in `stream-json` mode | Used by the Claude adapter's translation tests |

Files in `unit/` and `integration/` are named after the part of the code they test (`test_providers_claude.py`,
`test_api.py`, `test_cli.py`...), and each one starts with a docstring describing what it covers.

## How to run

```bash
uv run pytest -q                  # tudo (cerca de 20 s)
uv run pytest -q tests/unit       # só uma camada, pela pasta...
uv run pytest -q -m unit          # ...ou pelo marcador
uv run pytest -q -m "not e2e"     # tudo menos o ponta a ponta
uv run pytest -q -k sincroniza    # pelo nome

uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy   # os outros gates da CI
```

Markers (registered in `pyproject.toml`, with `--strict-markers`):

- `unit`, `integration` and `e2e` are applied by folder; no need to annotate.
- `posix` marks tests that use signals and process groups. Outside POSIX systems these tests are skipped,
  with the reason. The process check uses `psutil` and runs on Linux and macOS (CI runs on both).

## Main fixtures and helpers

Fixtures in `conftest.py`:

| Fixture | What it provides | When to use it |
|---|---|---|
| `home` (autouse) | `DARK_FACTORY_HOME` in a temporary directory and `DARK_FACTORY_PERSONA` removed | Always active. Request it by name only to read the path (e.g. the admin token) |
| `repo_remoto` | A bare repository for this test only, with `pyproject.toml` and `app.py` on main | Target repository of a factory, or merge destination |
| `fabrica` | `FactoryStore` with the default team, without cloning the target | Store, CLI, watchdog: anything that does not create a worktree |
| `fabrica_clonada` | The `fabrica` with the target already cloned | Anything that starts or integrates a task |
| `bancada` | The `Bancada` (below) | Spec flow rules called in sequence |
| `montar_cena` | A function that builds a `Cena` and stops the orchestrator at the end of the test | Orchestrator with scripted personas |

The **default team** (`support/equipe.py`) has Sofia (supervisor), Diego (dev) and Otto (PR reviewer), with their
UUIDs in `SOFIA`, `DIEGO` and `OTTO`. For one more person, use `RAFA` and `persona(...)`.

**`FakeAdapter` and `Cena`** (`support/orquestracao.py`): the production orchestrator with one `FakeAdapter` per session.
Each persona gets a script `async (orq, eu, msg) -> eventos`, which can call `orq.ferramentas` the way an agent
would. Ready to use: `calado`, `responde_ok` and `eco`. With `fluxo=fluxo_real`, the scene opens a PR and merges.

- `await cena.esperar_quieto()`: all sessions have stopped and the inboxes are empty.
- `await cena.esperar_ocioso()`: nothing is running, even with messages in the inbox. Use it to assert that something did *not*
  happen (factory paused, persona stuck).
- `await cena.ate(lambda: ...)`: waits for a condition, with a deadline.
- `cena.sessoes["Diego"]`: the adapters created for the persona, with what each one received (`recebidas`).
- If a script raises an exception, the test fails right away with `RoteiroFalhou` and shows the cause, instead of
  waiting for the timeout.

**`Bancada`** (`support/bancada.py`): tools and the real spec flow without an orchestrator. The test plays the role of the
personas, one step at a time: `b.spec(...)`, `b.tarefa(...)`, `await b.executar(...)` (Diego commits, Sofia
integrates), `b.commit_externo(...)`, `b.log_remoto()`. Use the Bancada for integration, gates, sync and PRs.
To find out who wakes up whom, use the `Cena`.

Other helpers:

- `support/git.py`: `git`, `commitar`, `commit_externo`, `log_main` and `pasta_de_trabalho`, which extracts the
  worktree from the `iniciar_tarefa` response.
- `support/servidor.py`: `servidor_no_ar(asgi)` starts a real uvicorn on port 0;
  `chamar_ferramenta(url, nome, ...)` talks MCP to it.
- `support/sessao.py`: `sessao_spec(tmp_path)` creates a minimal session for testing adapters, and `cli_falso`
  creates an executable that prints NDJSON.
- `support/dubles.py`: `CorreioMemoria` and `FluxoNulo`.

## How to write a new test

1. Pick the layer based on what the test touches and put the test in the file for the part of the code under test (or create
   `test_<parte>.py`, with a one-line docstring).
2. Give the test a name that states the behavior: `test_<sujeito>_<o que acontece>` (subject, what happens). One behavior per
   test; a short docstring when the name is not enough (the why, the script of a scenario).
3. Build the scenario with the fixtures and `support/`. If a helper serves more than one file, it goes into
   `support/`, never inside another `test_*.py`.
4. No `sleep` for waiting: use `cena.ate`, `cena.esperar_quieto` or `cena.esperar_ocioso`. A flaky test
   is fixed by isolating the cause, never with a retry.
5. Run the test and watch it fail for the right reason before writing the code.

Example: a persona that replies in the chat.

```python
from dark_factory.domain.models import Persona
from dark_factory.orchestrator.runtime import Orquestrador
from dark_factory.providers.base import AdapterEvent
from dark_factory.store.factory_store import FactoryStore
from tests.support.equipe import DIEGO
from tests.support.orquestracao import MontarCena, mensagem_para


async def test_persona_responde_a_mensagem_no_chat(fabrica: FactoryStore, montar_cena: MontarCena) -> None:
    async def diego(orq: Orquestrador, eu: Persona, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("texto", {"texto": "entendido"})]

    cena = montar_cena(fabrica, {"Diego": diego})
    mensagem_para(cena.orq, DIEGO, "comece pelo parser")
    await cena.esperar_quieto()

    assert "comece pelo parser" in cena.sessoes["Diego"][0].recebidas[0]
    assert cena.orq.supervisor.conversa(DIEGO)[-1]["texto"] == "entendido"
```
