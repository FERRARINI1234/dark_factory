from __future__ import annotations

import uuid

from dark_factory.domain.models import Message, MessageKind
from dark_factory.knowledge.graph import Knowledge
from dark_factory.knowledge.history import EMPTY_KNOWLEDGE_WARNING, empty_knowledge
from dark_factory.mcp_server.tools import Mail
from dark_factory.store.factory_store import FactoryStore, now


class Intake:
    """Delivers the requests in requests/inbox/ (UI, CLI, chat, file, admin MCP) to the Supervisor."""

    def __init__(self, store: FactoryStore, mail: Mail) -> None:
        self.store = store
        self.mail = mail

    def deliver_pending(self) -> int:
        supervisor = self.store.load_factory().supervisor
        if not supervisor:
            return 0
        delivered_items = 0
        pending_ones = self.store.pending_requests()
        bootstrap = f"\n\n{EMPTY_KNOWLEDGE_WARNING}" if pending_ones and self._empty_knowledge() else ""
        for d in pending_ones:
            issue_link = (
                f'\n\nIt came from issue {d.issue}: pass issue="{d.issue}" to create_spec so the PR closes it.'
                if d.issue
                else ""
            )
            text = (
                f"New request ({d.source}, priority {d.priority}): {d.title}\n\n{d.text}\n\n"
                "Turn it into a spec (create_spec), break it into tasks and assign them to the team."
                f"{issue_link}{bootstrap}"
            )
            self.mail.deliver(Message(str(uuid.uuid4()), "owner", supervisor, MessageKind.SYSTEM, text, now()))
            self.store.accept_request(d)
            delivered_items += 1
        if delivered_items:
            self.store.commit(f"requests: {delivered_items} accepted")
        return delivered_items

    def _empty_knowledge(self) -> bool:
        factory = self.store.load_factory()
        return empty_knowledge(Knowledge(self.store.root, factory.external_knowledge, factory.base_branch).reload())
