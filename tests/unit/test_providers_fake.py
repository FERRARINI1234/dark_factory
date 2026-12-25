"""FakeAdapter: the provider double that runs a script instead of an LLM."""

from __future__ import annotations

from pathlib import Path

from dark_factory.providers.base import AdapterEvent, SessionSpec
from dark_factory.providers.fake import FakeAdapter
from tests.support.session import session_spec


async def test_each_message_runs_the_script_and_publishes_the_turn_events(tmp_path: Path) -> None:
    async def script(spec: SessionSpec, msg: str) -> list[AdapterEvent]:
        return [AdapterEvent("text", {"text": f"echo: {msg}"})]

    a = FakeAdapter(script)
    await a.start(session_spec(tmp_path), "hi")
    texts = []
    async for ev in a.events():
        if ev.kind == "text":
            texts.append(ev.data["text"])
        if ev.kind == "turn_end":
            break
    await a.stop()
    assert texts == ["echo: hi"]


async def test_exception_in_the_script_becomes_an_error_event_with_its_repr(tmp_path: Path) -> None:
    async def script(spec: SessionSpec, msg: str) -> list[AdapterEvent]:
        raise RuntimeError("broken script")

    a = FakeAdapter(script)
    await a.start(session_spec(tmp_path), "hi")
    errors = []
    async for ev in a.events():
        if ev.kind == "error":
            errors.append(ev.data["stderr"])
        if ev.kind == "turn_end":
            break
    await a.stop()
    assert errors == ["RuntimeError('broken script')"]
