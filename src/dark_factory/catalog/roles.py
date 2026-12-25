from __future__ import annotations

import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import frontmatter

from dark_factory.domain.models import Agent, Factory, slugify
from dark_factory.store.frontmatter_io import write_md

BUILTIN_FOLDER = Path(__file__).parent / "builtin"
"""Roles that ship with the factory (e.g. librarian). A role with the same name in the factory or a catalog wins."""


class RoleNotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class Role:
    name: str
    path: Path
    source: str
    description: str
    body: str

    @property
    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")


def _read_role(file: Path, source: str) -> Role | None:
    try:
        post = frontmatter.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = post.metadata.get("name")
    if not name:
        return None
    description = str(post.metadata.get("description") or "").strip()
    return Role(str(name), file, source, description, post.content)


class Catalog:
    """Roles from the FACTORY.md catalog folders, the factory's roles/ folder or a standalone .md file."""

    def __init__(self, factory: Factory) -> None:
        self.factory = factory

    @property
    def factory_folder(self) -> Path:
        return self.factory.root / "roles"

    def _sources(self) -> Iterable[tuple[Path, str]]:
        yield self.factory_folder, "factory (roles/)"
        for cat in self.factory.role_catalogs:
            yield Path(cat.path).expanduser(), f"{cat.provider.value} catalog ({cat.path})"
        yield BUILTIN_FOLDER, "built-in (dark_factory)"

    def list_all(self) -> list[Role]:
        seen: dict[str, Role] = {}
        for folder, source in self._sources():
            if not folder.is_dir():
                continue
            for file in sorted(folder.rglob("*.md")):
                role = _read_role(file, source)
                if role and role.name not in seen:
                    seen[role.name] = role
        return sorted(seen.values(), key=lambda a: a.name)

    def resolver(self, reference: str) -> Role:
        """Accepts the name of a catalog role or the path of a .md file."""
        path = Path(reference).expanduser()
        if reference.endswith(".md") and path.is_file():
            role = _read_role(path, f"file ({path})")
            if role:
                return role
            return Role(path.stem, path, f"file ({path})", "", path.read_text(encoding="utf-8"))
        for role in self.list_all():
            if role.name == reference:
                return role
        raise RoleNotFound(reference)

    @staticmethod
    def used_by(role: Role, agents: Iterable[Agent]) -> list[Agent]:
        return [p for p in agents if p.role in (role.name, str(role.path))]

    def save_text(self, role: Role, text: str) -> Role:
        frontmatter.loads(text)
        role.path.write_text(text, encoding="utf-8")
        return self.resolver(str(role.path)) if role.path.suffix == ".md" else role

    def duplicate(self, role: Role, suffix: str) -> Role:
        new_name = f"{role.name}-{slugify(suffix)}"
        post = frontmatter.loads(role.text)
        meta = dict(post.metadata)
        meta["name"] = new_name
        destination = self.factory_folder / f"{new_name}.md"
        write_md(destination, meta, post.content)
        return self.resolver(str(destination))

    def import_(self, file: Path) -> Role:
        destination = self.factory_folder / file.name
        self.factory_folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, destination)
        return self.resolver(str(destination))
