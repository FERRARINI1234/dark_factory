"""Writing knowledge: save and update notes, link nodes and promote a note to a shared knowledge base."""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from dark_factory.domain.models import slugify
from dark_factory.knowledge.graph import Graph
from dark_factory.knowledge.note import LINK, RELATIONS_SECTION
from dark_factory.knowledge.taxonomy import CONFIDENCES, FOLDER_BY_TYPE, RELATIONS, TYPES
from dark_factory.store.frontmatter_io import read_md, write_md


class InvalidWrite(ValueError):
    """The write request breaks the vocabulary or points to something that does not exist."""


def _validate(kind: str, relations: Sequence[tuple[str, str]], confidence: str) -> None:
    if kind not in TYPES:
        raise InvalidWrite(f"kind '{kind}' does not exist. Use one of: {', '.join(sorted(TYPES))}.")
    if confidence not in CONFIDENCES:
        raise InvalidWrite(f"confidence must be one of: {', '.join(sorted(CONFIDENCES))}.")
    for rel, _ in relations:
        if rel not in RELATIONS:
            raise InvalidWrite(f"relation '{rel}' does not exist. Use one of: {', '.join(sorted(RELATIONS))}.")


def _resolve_targets(graph: Graph, relations: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    resolved = []
    for rel, target in relations:
        destination = graph.resolver(target)
        if destination is None:
            raise InvalidWrite(
                f"'{target}' is not in knowledge. Search for the right node before linking, or create it."
            )
        resolved.append((rel, destination))
    return resolved


def _relations_section(relations: Sequence[tuple[str, str]]) -> str:
    return "## Relations\n" + "".join(f"- {r} [[{a}]]\n" for r, a in relations)


def _without_relations_section(body: str) -> tuple[str, list[str]]:
    """Splits the body from the lines of the relations section (which is rewritten)."""
    section = RELATIONS_SECTION.search(body)
    if not section:
        return body.rstrip(), []
    rest = body[section.end() :]
    end = re.search(r"^##\s", rest, re.MULTILINE)
    block = rest[: end.start()] if end else rest
    after = rest[end.start() :] if end else ""
    lines = [ln.strip() for ln in block.splitlines() if ln.strip().startswith(("-", "*"))]
    return (body[: section.start()].rstrip() + ("\n\n" + after.strip() if after.strip() else "")).rstrip(), lines


class KnowledgeWriter:
    def __init__(self, factory_root: Path) -> None:
        self.base = factory_root / "knowledge"

    def path(self, id: str) -> Path:
        return self.base / f"{id}.md"

    def id_for(self, kind: str, title: str) -> str:
        folder = FOLDER_BY_TYPE[kind]
        name = "MAP" if kind == "map" else slugify(title)[:60]
        return f"{folder}/{name}" if folder else name

    def register(
        self,
        graph: Graph,
        *,
        author: str,
        kind: str,
        title: str,
        description: str,
        body: str = "",
        relations: Sequence[tuple[str, str]] = (),
        sources: Sequence[str] = (),
        tags: Sequence[str] = (),
        confidence: str = "verified",
        id: str | None = None,
    ) -> tuple[str, bool]:
        """Creates the note (or updates it if `id` exists or the title maps to the same file). Returns (id, created)."""
        _validate(kind, relations, confidence)
        target = id or self.id_for(kind, title)
        existing = graph.nodes.get(target)
        if existing is not None and existing.read_only:
            raise InvalidWrite(f"'{target}' is in a read-only region ({existing.region}).")
        resolved = _resolve_targets(graph, relations)
        path = self.path(target)
        created = not path.exists()
        old_lines: list[str] = []
        if not created:
            _, old_body = read_md(path)
            _, old_lines = _without_relations_section(old_body)
            body = body or _without_relations_section(old_body)[0]
        new_lines = [f"- {r} [[{a}]]" for r, a in resolved]
        lines = old_lines + [n for n in new_lines if n not in old_lines]
        meta = {
            "kind": kind,
            "title": title,
            "description": description.strip().splitlines()[0] if description.strip() else "",
            "tags": list(tags),
            "sources": list(sources),
            "confidence": confidence,
            "updated_at": date.today().isoformat(),
            "author": author,
        }
        text = body.strip() or f"# {title}"
        if lines:
            text += "\n\n## Relations\n" + "\n".join(lines)
        write_md(path, meta, text + "\n")
        return target, created

    def link(self, graph: Graph, start: str, relation: str, target: str) -> str:
        _validate("note", [(relation, target)], "verified")
        source = graph.resolver(start)
        if source is None:
            raise InvalidWrite(f"'{start}' is not in knowledge.")
        if graph.nodes[source].read_only:
            raise InvalidWrite(f"'{source}' is in a read-only region; link from a knowledge note.")
        ((_, destination),) = _resolve_targets(graph, [(relation, target)])
        path = self.path(source)
        meta, body = read_md(path)
        without, lines = _without_relations_section(body)
        new = f"- {relation} [[{destination}]]"
        if new not in lines:
            lines.append(new)
        meta["updated_at"] = date.today().isoformat()
        write_md(path, meta, without + "\n\n## Relations\n" + "\n".join(lines) + "\n")
        return f"{source} {relation} {destination}"

    def promote(self, graph: Graph, id: str, kb: Path) -> str:
        """Moves the note to the shared knowledge base `kb` and rewrites knowledge links to `[[kb:<name>/...]]`."""
        source = graph.resolver(id)
        if source is None or graph.nodes[source].region != "knowledge":
            raise InvalidWrite(f"'{id}' is not a knowledge note of this factory.")
        kb_name = kb.name.strip().lower().replace(" ", "-")
        destination_rel = source.rsplit("/", 1)[-1] if "/" in source else source
        destination = kb / f"{destination_rel}.md"
        if destination.exists():
            raise InvalidWrite(f"{kb} already has {destination_rel}.md.")
        new_id = f"kb:{kb_name}/{destination_rel}"
        kb.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.path(source)), destination)
        old_names = {source.lower(), source.rsplit("/", 1)[-1].lower()}
        for file in self.base.rglob("*.md"):
            text = file.read_text("utf-8")

            def swap(m: re.Match[str]) -> str:
                return f"[[{new_id}]]" if m.group(1).strip().lower() in old_names else m.group(0)

            rewritten = LINK.sub(swap, text)
            if rewritten != text:
                file.write_text(rewritten, encoding="utf-8")
        return new_id
