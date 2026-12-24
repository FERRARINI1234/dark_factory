# Adding a provider

A provider is an agent CLI that runs one persona's session: Claude Code (`claude`) and Cursor (`agent`) today.
Adding one means writing an adapter, recording its stream, and passing the contract check.

## 1. Start with a spike

Before writing code, run the CLI by hand in headless mode and save its machine-readable output:

- How do you start a session with a prompt and get a stream of JSON events?
- How do you resume a session (an id you can pass back)?
- Where are the text, the tool calls, the token usage, the cost and the end of the turn?
- Can it deny shell commands or file paths? If not, its personas only run at the `sandbox` isolation level
  (see [`ISOLATION.md`](ISOLATION.md)) and `doctor` must say so.

Save one simple turn and one multi-turn conversation to `tests/fixtures/streams/<provider>_*.jsonl`.

## 2. Write the adapter

Create `src/dark_factory/providers/<provider>.py` implementing the `ProviderAdapter` protocol from
`providers/base.py`:

```python
class ProviderAdapter(Protocol):
    nome: str

    @property
    def sessao_id(self) -> str | None: ...                    # id used to resume the session
    async def start(self, spec: SessaoSpec, primeira_mensagem: str) -> None: ...
    async def send(self, mensagem: str) -> None: ...           # a new turn
    async def interrupt(self, mensagem: str) -> None: ...      # urgent message during a turn
    async def stop(self) -> None: ...
    def eventos(self) -> AsyncIterator[AdapterEvent]: ...      # text, tool use, usage, end of turn
```

Keep the translation of one raw event into `AdapterEvent`s in a pure function (`traduzir`, as in `claude.py`
and `cursor.py`) so it can be tested from the fixtures without a process. Use the helpers in `base.py`:
`iniciar_processo` (process group, environment), `ler_ndjson`, `FilaDeEventos` and `encerrar_processo`.

`SessaoSpec` carries what the session must respect: the working directory (the persona's worktree), the model,
the composed context file, the MCP servers, the denied commands and the isolation boundary (`fronteira`).
Translate them into the CLI's own flags or settings files.

## 3. Register it

- Add the value to `Provedor` in `domain/models.py` and the class to the map in `providers/__init__.py`.
- Add its default binary and test model to `providers/contrato.py`, and its CLI to `doctor` in `cli.py`.
- Add suggested models to `telemetry/pricing.py` (with prices, if the CLI does not report cost).
- If it cannot enforce the `regras` level, make `nivel_efetivo` in `providers/isolamento.py` demote it.

## 4. Test it

- **Translation:** unit tests that feed the recorded fixtures to `traduzir` and check text, usage, session id and
  end of turn (see `tests/unit/test_providers_claude.py`).
- **Contract:** `dark-factory verificar-provedores --provedor <provider>` runs two real turns (new and resumed)
  and checks text, usage, the session id, that the resume kept the session and that the cost stayed under
  US$ 0.05. The validated version is saved and `doctor` warns when the installed CLI changes.
- **Smoke:** one real spec with a persona of the new provider, from demand to merge.
