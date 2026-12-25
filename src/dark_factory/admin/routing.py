"""Which factory a request goes to when nobody said: the one named, the one for the current folder, the only one;
otherwise, ask."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from dark_factory.admin.factories import resolve_factory
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore
from dark_factory.store.migration import open_factory


class AmbiguousFactory(LookupError):
    """More than one factory fits (or none): the caller asks the user, listing `candidates`."""

    def __init__(self, candidates: list[FactoryStore]) -> None:
        super().__init__("more than one factory can take the request" if candidates else "no factory registered")
        self.candidates = candidates


def registered() -> list[FactoryStore]:
    return [open_factory(p) for p in registry.load().factories if (p / "FACTORY.md").exists()]


def _normalize(url: str) -> str:
    """git@github.com:a/b.git and https://github.com/a/b become github.com/a/b; local paths become absolute."""
    if Path(url).expanduser().exists():
        return str(Path(url).expanduser().resolve())
    no_scheme = re.sub(r"^(?:\w+://)?(?:[^@/]+@)?", "", url.strip()).replace(":", "/", 1)
    return no_scheme.removesuffix("/").removesuffix(".git").lower()


def _folder_source(folder: Path) -> set[str]:
    """The folder's git root and its origin remote, normalized."""
    targets = set()
    for args in (["rev-parse", "--show-toplevel"], ["remote", "get-url", "origin"]):
        output = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
        if output.returncode == 0 and output.stdout.strip():
            targets.add(_normalize(output.stdout.strip()))
    return targets


def cited(text: str, candidates: list[FactoryStore]) -> list[FactoryStore]:
    return [
        s for s in candidates if re.search(rf"(?<!\w){re.escape(s.load_factory().name)}(?!\w)", text, re.IGNORECASE)
    ]


def of_folder(folder: Path, candidates: list[FactoryStore]) -> list[FactoryStore]:
    """The factory whose folder contains `folder`, or whose target repository is the git of `folder`."""
    folder = folder.resolve()
    inside = [s for s in candidates if folder.is_relative_to(s.root.resolve())]
    if inside:
        return inside
    source = _folder_source(folder)
    return [s for s in candidates if _normalize(s.load_factory().target_repo) in source]


def resolve_destination(text: str, reference: str | None, folder: Path) -> FactoryStore:
    """1. the factory given; 2. the one named in the text; 3. the one for the current folder; 4. the only one
    registered. Otherwise, `AmbiguousFactory` with the options."""
    if reference:
        return resolve_factory(reference)
    all_items = registered()
    if len(found_items := cited(text, all_items)) == 1:
        return found_items[0]
    if len(found_items := of_folder(folder, all_items)) == 1:
        return found_items[0]
    if len(all_items) == 1:
        return all_items[0]
    raise AmbiguousFactory(all_items)
