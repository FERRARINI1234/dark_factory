from __future__ import annotations

import re
import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from dark_factory.domain.models import Agent, Factory, Request, Spec, Task, TaskStatus, slugify
from dark_factory.domain.states import validate_task_transition
from dark_factory.store import codec
from dark_factory.store.frontmatter_io import append_section, read_md, read_md_text, write_md

GITIGNORE = "repo/\nworktrees/\n.runtime/\n"
FOLDERS = ("roles", "agents", "specs", "knowledge", "requests/inbox", "requests/accepted")
MEMORY_SECTIONS = ("About the project", "Owner preferences", "Learnings", "Mistakes to avoid")
TASKS_HEADING = "Completed tasks"
ABOUT = "About"
PERSONALITY = "Personality"
OLD_FOLDERS = {
    "adr": "knowledge/architecture/decisions",
    "notes": "knowledge/notes",
    "knowledgebase": "knowledge/notes",
}
"""Factories created before the knowledge base: these folders move into it (`migrate_to_knowledge`)."""
INITIAL_MAP = """# Project map

Still empty. The factory's first request builds the knowledge base: overview, components, patterns, business rules.

Regions: business/ · architecture/ · patterns/ · operations/ · code/ · history/ · notes/
"""


class NotFound(LookupError):
    pass


def now() -> datetime:
    return datetime.now().astimezone()


class FactoryStore:
    """The only writer of the factory files. Everything that goes into the factory git goes through here."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._saved_factory = False

    # ---------- structure ----------
    @classmethod
    def create(cls, factory: Factory) -> FactoryStore:
        root = factory.root
        root.mkdir(parents=True, exist_ok=True)
        for folder in FOLDERS:
            (root / folder).mkdir(parents=True, exist_ok=True)
            (root / folder / ".gitkeep").touch()
        (root / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        write_md(root / "knowledge" / "MAP.md", {"kind": "map", "title": f"Map of {factory.name}"}, INITIAL_MAP)
        store = cls(root)
        store.save_factory(factory)
        if not (root / ".git").exists():
            store._git("init", "-q", "-b", "main")
        store.commit(f"factory: create {factory.name}")
        return store

    @property
    def runtime(self) -> Path:
        return self.root / ".runtime"

    # ---------- factory ----------
    def load_factory(self) -> Factory:
        meta, body = read_md(self.root / "FACTORY.md")
        title = f"# {meta.get('name', '')}"
        description = body.strip().removeprefix(title).strip()
        return codec.factory_from_meta(self.root, meta, description)

    def save_factory(self, factory: Factory) -> None:
        body = f"# {factory.name}\n\n{factory.description}".rstrip()
        write_md(self.root / "FACTORY.md", codec.factory_to_meta(factory), body)
        self._saved_factory = True

    def load_committed_factory(self) -> Factory:
        """FACTORY.md as of the last commit: what counts for the checks, which agents cannot change from the shell."""
        r = subprocess.run(["git", "show", "HEAD:FACTORY.md"], cwd=self.root, capture_output=True, text=True)
        if r.returncode != 0:
            return self.load_factory()
        meta, body = read_md_text(r.stdout)
        return codec.factory_from_meta(self.root, meta, body.strip().removeprefix(f"# {meta.get('name', '')}").strip())

    def factory_changed_outside(self) -> bool:
        """FACTORY.md changed on disk without going through save_factory (e.g. edited from an agent's shell)."""
        return bool(self._git_optional("status", "--porcelain", "--", "FACTORY.md"))

    # ---------- agents ----------
    def _agent_folder(self, uuid: str) -> Path:
        found = sorted((self.root / "agents").glob(f"{uuid}-*"))
        if not found:
            raise NotFound(f"agent {uuid}")
        return found[0]

    def agent_exists(self, uuid: str) -> bool:
        return any((self.root / "agents").glob(f"{uuid}-*"))

    def list_agents(self) -> list[Agent]:
        agents = []
        for file in sorted((self.root / "agents").glob("*/AGENT.md")):
            meta, body = read_md(file)
            agents.append(codec.agent_from_meta(meta, _section(body, ABOUT)))
        return agents

    def get_agent(self, uuid: str) -> Agent:
        meta, body = read_md(self._agent_folder(uuid) / "AGENT.md")
        return codec.agent_from_meta(meta, _section(body, ABOUT), _section(body, PERSONALITY))

    def save_agent(self, agent: Agent) -> Path:
        try:
            folder = self._agent_folder(agent.uuid)
        except NotFound:
            folder = self.root / "agents" / agent.slug
        body = f"## {ABOUT}\n{agent.about.strip()}\n\n## Title\n{agent.title}\n"
        if agent.personality.strip():
            body += f"\n## {PERSONALITY}\n{agent.personality.strip()}\n"
        write_md(folder / "AGENT.md", codec.agent_to_meta(agent), body)
        if not (folder / "MEMORY.md").exists():
            write_md(folder / "MEMORY.md", {"agent": agent.uuid}, "".join(f"## {s}\n\n" for s in MEMORY_SECTIONS))
        if not (folder / "TASKS.md").exists():
            write_md(folder / "TASKS.md", {"agent": agent.uuid}, f"## {TASKS_HEADING}\n")
        return folder

    def read_memory(self, uuid: str) -> str:
        return read_md(self._agent_folder(uuid) / "MEMORY.md")[1]

    def append_memory(self, uuid: str, text: str, section: str = "Learnings") -> None:
        """Appends a dated line at the end of the section (created if missing, as in old memories)."""
        if section not in MEMORY_SECTIONS:
            raise ValueError(f"memory section '{section}' does not exist: {', '.join(MEMORY_SECTIONS)}")
        path = self._agent_folder(uuid) / "MEMORY.md"
        meta, body = read_md(path)
        line = f"- ({now():%Y-%m-%d}) {text.strip()}"
        write_md(path, meta, _insert_in_section(body, section, line))

    def rewrite_memory(self, uuid: str, text: str) -> int:
        """Replaces the memory with the consolidated version, keeping the four sections. Returns the line count."""
        path = self._agent_folder(uuid) / "MEMORY.md"
        meta, _ = read_md(path)
        body = text.strip() + "\n"
        for section in MEMORY_SECTIONS:
            if not re.search(rf"^## {re.escape(section)}\s*$", body, re.M):
                body += f"\n## {section}\n"
        write_md(path, meta, body)
        return len(body.splitlines())

    def append_history(self, uuid: str, line: str) -> None:
        append_section(self._agent_folder(uuid) / "TASKS.md", f"- {line.strip()}")

    # ---------- specs ----------
    def list_specs(self) -> list[Spec]:
        specs = []
        for file in sorted((self.root / "specs").glob("*/SPEC.md")):
            meta, body = read_md(file)
            specs.append(codec.spec_from_meta(meta, file.parent.name, body))
        return specs

    def get_spec(self, spec_id: str) -> Spec:
        for spec in self.list_specs():
            if spec.id.lower() == spec_id.lower():
                return spec
        raise NotFound(f"spec {spec_id}")

    def next_spec_id(self) -> str:
        numbers = [int(m.group(1)) for s in self.list_specs() if (m := re.search(r"(\d+)$", s.id))]
        return f"SPEC-{max(numbers, default=0) + 1:03d}"

    def save_spec(self, spec: Spec) -> None:
        write_md(self.root / "specs" / spec.folder / "SPEC.md", codec.spec_to_meta(spec), spec.body)
        for status in TaskStatus:
            (self.root / "specs" / spec.folder / "tasks" / status.value).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def folder_for_spec(spec_id: str, title: str) -> str:
        return f"{spec_id.lower()}-{slugify(title)[:40]}".rstrip("-")

    # ---------- tasks ----------
    def _tasks_folder(self, spec_id: str) -> Path:
        return self.root / "specs" / self.get_spec(spec_id).folder / "tasks"

    def list_tasks(self, spec_id: str) -> list[Task]:
        base = self._tasks_folder(spec_id)
        tasks = []
        for status in TaskStatus:
            for file in sorted((base / status.value).glob("T-*.md")):
                meta, body = read_md(file)
                tasks.append(codec.task_from_meta(meta, status, body))
        return sorted(tasks, key=lambda t: t.id)

    def get_task(self, spec_id: str, task_id: str) -> Task:
        for task in self.list_tasks(spec_id):
            if task.id == task_id:
                return task
        raise NotFound(f"{spec_id}/{task_id}")

    def next_task_id(self, spec_id: str) -> str:
        numbers = [int(t.id.split("-")[1]) for t in self.list_tasks(spec_id)]
        return f"T-{max(numbers, default=0) + 1:02d}"

    def save_task(self, task: Task) -> None:
        """Writes the task in its status folder. A status change moves the file, after validation."""
        base = self._tasks_folder(task.spec)
        previous = next(base.glob(f"*/{task.id}-*.md"), None)
        if previous is not None:
            old_meta, old_body = read_md(previous)
            current = codec.task_from_meta(old_meta, TaskStatus(previous.parent.name), old_body)
            if current.status is not task.status:
                validate_task_transition(replace(current, commit=task.commit, blocker=task.blocker), task.status)
            previous.unlink()
        destination = base / task.status.value / f"{task.id}-{slugify(task.title)[:40]}.md"
        write_md(destination, codec.task_to_meta(task), task.body)

    # ---------- knowledge (shortcuts) ----------
    def write_note(self, title: str, text: str, spec: str | None = None) -> Path:
        prefix = f"{now():%Y-%m-%d}-{spec.lower()}-" if spec else f"{now():%Y-%m-%d}-"
        path = self.root / "knowledge" / "notes" / f"{prefix}{slugify(title)[:50]}.md"
        meta = {"kind": "note", "title": title, "spec": spec, "updated_at": f"{now():%Y-%m-%d}"}
        write_md(path, meta, text)
        return path

    def write_adr(self, title: str, context: str, decision: str, consequences: str) -> Path:
        folder = self.root / "knowledge" / "architecture" / "decisions"
        numbers = [int(m.group(1)) for a in folder.glob("ADR-*.md") if (m := re.match(r"ADR-(\d+)", a.name))]
        number = max(numbers, default=0) + 1
        path = folder / f"ADR-{number:04d}-{slugify(title)[:50]}.md"
        body = f"# {title}\n\n## Context\n{context}\n\n## Decision\n{decision}\n\n## Consequences\n{consequences}\n"
        meta = {
            "kind": "decision",
            "title": title,
            "number": number,
            "status": "accepted",
            "updated_at": f"{now():%Y-%m-%d}",
        }
        write_md(path, meta, body)
        return path

    def promote_knowledge(self, title: str, text: str, author: str) -> Path:
        path = self.root / "knowledge" / "notes" / f"{slugify(title)[:60]}.md"
        if path.exists():
            append_section(path, f"\n- ({now():%Y-%m-%d}, {author}) {text.strip()}")
        else:
            meta = {"kind": "note", "title": title, "author": author, "updated_at": f"{now():%Y-%m-%d}"}
            write_md(path, meta, f"# {title}\n\n- {text.strip()}\n")
        return path

    def read_map(self) -> str:
        """Body of knowledge/MAP.md (without the front matter), or empty."""
        path = self.root / "knowledge" / "MAP.md"
        return read_md(path)[1] if path.exists() else ""

    def migrate_to_knowledge(self) -> list[str]:
        """Factory from before the knowledge base: moves adr/, notes/ and knowledgebase/ into knowledge/ (with the kind
        in the front matter) and creates MAP.md. Idempotent. Returns what was moved (empty if nothing)."""
        moved: list[str] = []
        for old, new in OLD_FOLDERS.items():
            source = self.root / old
            if not source.is_dir():
                continue
            for file in sorted(source.glob("*.md")):
                meta, body = read_md(file)
                meta.setdefault("kind", "decision" if old == "adr" else "note")
                destination = self.root / new / file.name
                if destination.exists():
                    destination = destination.with_name(f"{file.stem}-{old}.md")
                write_md(destination, meta, body)
                file.unlink()
                moved.append(f"{old}/{file.name} → {destination.relative_to(self.root)}")
            for rest in source.iterdir():
                if rest.name == ".gitkeep":
                    rest.unlink()
            if not any(source.iterdir()):
                source.rmdir()
        map_data = self.root / "knowledge" / "MAP.md"
        if not map_data.exists():
            name = self.load_factory().name
            write_md(map_data, {"kind": "map", "title": f"Map of {name}"}, INITIAL_MAP)
            moved.append("knowledge/MAP.md created")
        return moved

    # ---------- requests ----------
    def submit_request(self, request: Request) -> Request:
        name = f"{request.created_at:%Y-%m-%d-%H%M%S}-{slugify(request.title)[:50]}.md"
        path = self.root / "requests" / "inbox" / name
        write_md(path, codec.request_to_meta(request), request.text)
        return replace(request, file=str(path.relative_to(self.root)))

    def pending_requests(self) -> list[Request]:
        pending = []
        for file in sorted((self.root / "requests" / "inbox").glob("*.md")):
            meta, body = read_md(file)
            pending.append(codec.request_from_meta(str(file.relative_to(self.root)), meta, body))
        return pending

    def accept_request(self, request: Request) -> None:
        source = self.root / request.file
        destination = self.root / "requests" / "accepted" / source.name
        write_md(destination, codec.request_to_meta(request), request.text)
        source.unlink(missing_ok=True)

    # ---------- factory git ----------
    def commit(self, message: str) -> bool:
        """Commits the state. FACTORY.md goes in only when it was written by save_factory."""
        self._git("add", "-A", "--", ".", ":!FACTORY.md")
        if self._saved_factory:
            self._git("add", "--", "FACTORY.md")
            self._saved_factory = False
        if not self._git("diff", "--cached", "--name-only").strip():
            return False
        identity: list[str] = []
        if not self._git_optional("config", "user.name"):
            identity = ["-c", "user.name=dark_factory", "-c", "user.email=dark_factory@localhost"]
        self._git(*identity, "commit", "-q", "-m", message)
        return True

    def _git_optional(self, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout


def _insert_in_section(body: str, section: str, line: str) -> str:
    m = re.search(rf"^## {re.escape(section)}[ \t]*(?:\n|\Z)(.*?)(?=^## |\Z)", body, re.S | re.M)
    if not m:
        return body.rstrip() + f"\n\n## {section}\n{line}\n"
    content = m.group(1).rstrip()
    updated = (content + "\n" if content else "") + line + "\n\n"
    header = body[: m.start(1)]
    return header + ("" if header.endswith("\n") else "\n") + updated + body[m.end(1) :].lstrip("\n")


def _section(body: str, title: str) -> str:
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return m.group(1).strip() if m else ""
