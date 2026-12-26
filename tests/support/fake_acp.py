"""A fake ACP agent, run as a process by the Antigravity adapter tests.

It logs every message it receives to $FAKE_ACP_LOG and answers by the prompt text:
`slow` waits for `session/cancel`; `run <command>` asks permission and says what it got; `read <path>` reads the
file; `die` exits; anything else is echoed back in two chunks."""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

log = open(os.environ["FAKE_ACP_LOG"], "a", encoding="utf-8")  # noqa: SIM115
next_id = 1000


def send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def update(session: str, body: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": body}})


def chunk(session: str, text: str) -> None:
    update(session, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


def reply(request_id: int, result: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def read() -> dict[str, Any]:
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    message: dict[str, Any] = json.loads(line)
    log.write(line)
    log.flush()
    return message


def turn(request_id: int, session: str, text: str) -> None:
    global next_id
    if text == "die":
        sys.exit(3)
    if text == "slow":
        while read().get("method") != "session/cancel":
            pass
        reply(request_id, {"stopReason": "cancelled", "usage": {}})
        return
    if text.startswith("run "):
        next_id += 1
        call = {"toolCallId": "t1", "kind": "execute", "title": text[4:], "rawInput": {"CommandLine": text[4:]}}
        update(session, {"sessionUpdate": "tool_call", "name": "run_command", **call, "status": "pending"})
        options = [{"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]
        send(
            {
                "jsonrpc": "2.0",
                "id": next_id,
                "method": "session/request_permission",
                "params": {"sessionId": session, "toolCall": call, "options": options},
            }
        )
        answer = read()
        chunk(session, f"permission: {answer['result']['outcome'].get('optionId')}")
    elif text.startswith("read "):
        try:
            with open(text[5:], encoding="utf-8") as file:
                chunk(session, f"content: {file.read()}")
        except OSError as exc:
            chunk(session, f"cannot read: {type(exc).__name__}")
    else:
        chunk(session, "echo: ")
        chunk(session, text)
    update(session, {"sessionUpdate": "usage_update", "used": 1234, "size": 100000})
    usage = {"inputTokens": 10, "outputTokens": 2, "thoughtTokens": 1, "cachedReadTokens": 5, "cachedWriteTokens": 0}
    reply(request_id, {"stopReason": "end_turn", "usage": usage})


while True:
    m = read()
    method, params = m.get("method"), m.get("params") or {}
    if method == "initialize":
        reply(m["id"], {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}})
    elif method == "session/new":
        reply(m["id"], {"sessionId": "s-new"})
    elif method == "session/load":
        chunk(params["sessionId"], "old history")
        time.sleep(0.05)
        reply(m["id"], {})
    elif method == "session/set_model":
        reply(m["id"], {})
    elif method == "session/prompt":
        turn(m["id"], params["sessionId"], params["prompt"][0]["text"])
