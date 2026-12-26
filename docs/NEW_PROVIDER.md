# Adding a provider

A provider is an agent CLI that runs one agent's session: Claude Code (`claude`), Cursor (`agent`), OpenCode
(`opencode`) and Antigravity (`agy`) today. Adding one means writing an adapter, recording its stream, and passing the contract check.

## 1. Start with a spike

Before writing code, run the CLI by hand in headless mode and save its machine-readable output:

- How do you start a session with a prompt and get a stream of JSON events?
- How do you resume a session (an id you can pass back)?
- Where are the text, the tool calls, the token usage, the cost and the end of the turn?
- Can it deny shell commands or file paths? If not, its agents only run at the `sandbox` isolation level
  (see [`ISOLATION.md`](ISOLATION.md)) and `doctor` must say so.

Save one simple turn and one multi-turn conversation to `tests/fixtures/streams/<provider>_*.jsonl`.

## 2. Write the adapter

Create `src/dark_factory/providers/<provider>.py` implementing the `ProviderAdapter` protocol from
`providers/base.py`:

```python
class ProviderAdapter(Protocol):
    name: str

    @property
    def session_id(self) -> str | None: ...                   # id used to resume the session
    async def start(self, spec: SessionSpec, first_message: str) -> None: ...
    async def send(self, message: str) -> None: ...            # a new turn
    async def interrupt(self, message: str) -> None: ...       # urgent message during a turn
    async def stop(self) -> None: ...
    def events(self) -> AsyncIterator[AdapterEvent]: ...       # text, tool use, usage, end of turn
```

Keep the translation of one raw event into `AdapterEvent`s in a pure function (`translate`, as in `claude.py`
and `cursor.py`) so it can be tested from the fixtures without a process. Use the helpers in `base.py`:
`start_process` (process group, environment), `read_ndjson`, `EventQueue` and `stop_process`. A CLI that runs one
process per turn can build on `per_turn.py`, as Cursor and OpenCode do. A CLI that speaks the Agent Client
Protocol can use the client in `acp.py`, as Antigravity does.

`SessionSpec` carries what the session must respect: the working directory (the agent's worktree), the model,
the composed context file, the MCP servers, the denied commands and the isolation boundary (`boundary`).
Translate them into the CLI's own flags or settings files.

## 3. Register it

- Add the value to `Provider` in `domain/models.py` and the class to `FACTORIES` in `providers/__init__.py`.
- Add its default binary and test model to `providers/contract.py`, and its CLI to `doctor` in `cli.py`.
- Add suggested models to `telemetry/pricing.py` (with prices, if the CLI does not report cost).
- If it has no sandbox of its own that restricts reads, add it to `RULES_ONLY_PROVIDERS` in
  `providers/isolation.py`: `effective_level` then keeps it at `rules` when the factory asks for `sandbox`.
- If its file tools ignore deny rules, add it to `SANDBOX_ONLY_PROVIDERS` and run its process through
  `sandboxed()`: from the `rules` level it then runs in the system sandbox.

## 4. Test it

- **Translation:** unit tests that feed the recorded fixtures to `translate` and check text, usage, session id and
  end of turn (see `tests/unit/test_providers_claude.py`).
- **Contract:** `dark-factory check-providers --provider <provider>` runs two real turns (new and resumed)
  and checks text, usage, the session id, that the resume kept the session and that the cost stayed under
  US$ 0.05. The validated version is saved and `doctor` warns when the installed CLI changes.
- **Smoke:** one real spec with an agent of the new provider, from request to merge.
