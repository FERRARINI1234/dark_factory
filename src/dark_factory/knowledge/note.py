"""A knowledge note: a `.md` file with front matter, a body and a `## Relations` section of typed links."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from dark_factory.store.frontmatter_io import read_md_text

LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
RELATION = re.compile(r"^\s*[-*]\s*([a-z_]+)\s+\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
RELATIONS_SECTION = re.compile(r"^##\s+Relations\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Relation:
    kind: str
    target: str


@dataclass(frozen=True, slots=True)
class Note:
    """`id` is the path without `.md`, prefixed with the region when it is external (`kb:dax/...`, `repo:docs/...`)."""

    id: str
    region: str
    kind: str
    title: str
    description: str
    body: str
    tags: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    confidence: str = "verified"
    updated_at: str | None = None
    author: str | None = None
    relations: tuple[Relation, ...] = field(default_factory=tuple)

    @property
    def read_only(self) -> bool:
        return self.region != "knowledge"


def _list(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return (str(value),)


def _title_from_body(body: str, default: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return default


def _first_paragraph(body: str) -> str:
    for block in re.split(r"\n\s*\n", body):
        text = " ".join(line.strip() for line in block.splitlines() if not line.lstrip().startswith("#")).strip()
        if text and not text.startswith(("-", "*", "|", "```")):
            return text[:200]
    return ""


def _relations(body: str) -> tuple[Relation, ...]:
    """`- kind [[target]]` lines in the relations section are typed; any other `[[link]]` becomes `mentions`."""
    typed: list[Relation] = []
    section = RELATIONS_SECTION.search(body)
    free_text = body
    if section:
        end = re.search(r"^##\s", body[section.end() :], re.MULTILINE)
        block = body[section.end() : section.end() + end.start()] if end else body[section.end() :]
        free_text = body[: section.start()] + (body[section.end() + end.start() :] if end else "")
        for line in block.splitlines():
            if m := RELATION.match(line):
                typed.append(Relation(m.group(1), m.group(2).strip()))
    loose_items = [Relation("mentions", m.group(1).strip()) for m in LINK.finditer(free_text)]
    seen: set[tuple[str, str]] = set()
    all_items: list[Relation] = []
    for r in [*typed, *loose_items]:
        if (r.kind, r.target) not in seen:
            seen.add((r.kind, r.target))
            all_items.append(r)
    return tuple(all_items)


def read_note(text: str, id: str, region: str = "knowledge", default_kind: str = "note") -> Note:
    meta, body = read_md_text(text)
    name = id.rsplit("/", 1)[-1]
    title = str(meta.get("title") or _title_from_body(body, name))
    description = str(meta.get("description") or _first_paragraph(body))
    # Decision records (ADRs) keep their date under `data`.
    updated = meta.get("updated_at") or meta.get("data")
    return Note(
        id=id,
        region=region,
        kind=str(meta.get("kind") or default_kind),
        title=title,
        description=description,
        body=body,
        tags=_list(meta.get("tags")),
        sources=_list(meta.get("sources")),
        confidence=str(meta.get("confidence") or "verified"),
        updated_at=str(updated) if updated else None,
        author=str(meta["author"]) if meta.get("author") else None,
        relations=_relations(body),
    )
