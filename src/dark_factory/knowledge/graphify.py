"""Optional Graphify integration (https://github.com/graphify-labs/graphify): builds the `code/` knowledge
region from its code graph, one note per module, with `depends_on` between modules.

Without Graphify installed nothing changes: the Librarian writes the `code/` region (knowledge-map-code).
Only the `--code-only` mode is used (local AST, no LLM and no API key).
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from dark_factory.domain.models import slugify
from dark_factory.store.frontmatter_io import read_md, write_md

EXECUTABLE = "graphify"
GENERATED_BY = "graphify"
MODULE_LIMIT = 400
DEPENDENCY_RELATIONS = {"imports", "imports_from", "calls", "uses", "inherits", "references", "indirect_call"}
INSTALL = "uv tool install graphifyy"


class GraphifyUnavailable(RuntimeError):
    pass


@dataclass
class Module:
    path: str
    docstring: str = ""
    define: list[str] = field(default_factory=list)
    depends: set[str] = field(default_factory=set)
    degree: int = 0

    @property
    def id(self) -> str:
        return "code/" + slugify(self.path.rsplit(".", 1)[0].replace("/", "-"))[:80]

    @property
    def description(self) -> str:
        if self.docstring:
            return self.docstring.split("\n", 1)[0][:200]
        return ("Defines " + ", ".join(self.define[:6])) if self.define else f"Module {self.path}."


@dataclass(frozen=True, slots=True)
class Result:
    created_items: int
    updated_items: int
    preserved: int
    cut_items: int

    def text(self) -> str:
        parts = [f"{self.created_items} module note(s) created", f"{self.updated_items} updated"]
        if self.preserved:
            parts.append(f"{self.preserved} kept because they were written by hand")
        if self.cut_items:
            parts.append(f"{self.cut_items} loosely linked module(s) left out (limit {MODULE_LIMIT})")
        return "Graphify: " + ", ".join(parts) + "."


def is_available() -> str | None:
    return shutil.which(EXECUTABLE)


def _line(node: dict[str, Any]) -> int:
    text = str(node.get("source_location") or "L0").lstrip("L").split("-", 1)[0]
    return int(text) if text.isdigit() else 0


def _public(label: str) -> bool:
    """Module-level classes and functions; methods (`.x()`) and private names (`_x`) are left out."""
    return bool(label) and not label.startswith((".", "_"))


def graph_modules(data: dict[str, Any]) -> list[Module]:
    """Groups the Graphify graph of functions and classes into modules (one per source file)."""
    node_file: dict[str, str] = {}
    modules: dict[str, Module] = {}
    docstrings: dict[str, tuple[int, str]] = {}
    for node in data.get("nodes", []):
        file = node.get("source_file")
        if not file:
            continue
        node_file[str(node["id"])] = file
        m = modules.setdefault(file, Module(file))
        label = str(node.get("label") or "")
        if node.get("file_type") == "rationale":
            line = _line(node)
            if file not in docstrings or line < docstrings[file][0]:
                docstrings[file] = (line, label)
        elif node.get("file_type") == "code" and _public(label) and label != Path(file).name:
            m.define.append(label)
    for file, (_, text) in docstrings.items():
        modules[file].docstring = text
    for m in modules.values():
        m.define.sort(key=lambda r: (r.endswith(")"), r.lower()))
    for edge in data.get("links", data.get("edges", [])):
        if edge.get("relation") not in DEPENDENCY_RELATIONS:
            continue
        sender, recipient = node_file.get(str(edge.get("source"))), node_file.get(str(edge.get("target")))
        if sender and recipient and sender != recipient:
            if recipient not in modules[sender].depends:
                modules[sender].degree += 1
                modules[recipient].degree += 1
            modules[sender].depends.add(recipient)
    return sorted(modules.values(), key=lambda m: m.path)


def extract(repo_bare: Path, branch: str, executable: str, timeout_s: int = 900) -> dict[str, Any]:
    """Exports the base branch of the clone (git archive), runs Graphify --code-only and returns graph.json."""
    with tempfile.TemporaryDirectory(prefix="df-graphify-") as tmp:
        target = Path(tmp) / "target"
        target.mkdir()
        tar = subprocess.run(["git", "-C", str(repo_bare), "archive", branch], capture_output=True, check=False)
        if tar.returncode != 0:
            raise GraphifyUnavailable(f"could not export {branch}: {tar.stderr.decode(errors='replace')}")
        with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as file:
            file.extractall(target, filter="data")
        output = Path(tmp) / "output"
        r = subprocess.run(
            [executable, "extract", str(target), "--code-only", "--out", str(output)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        graph = output / "graphify-out" / "graph.json"
        if r.returncode != 0 or not graph.exists():
            raise GraphifyUnavailable(f"Graphify failed ({r.returncode}): {(r.stderr or r.stdout)[-800:]}")
        data: dict[str, Any] = json.loads(graph.read_text(encoding="utf-8"))
        return data


def _body(m: Module, ids: dict[str, str]) -> str:
    lines = [f"# {m.path}", ""]
    if m.docstring:
        lines += [m.docstring, ""]
    if m.define:
        lines += ["## Defines", *(f"- `{d}`" for d in m.define[:40]), ""]
    deps = sorted(ids[d] for d in m.depends if d in ids)
    if deps:
        lines += ["## Relations", *(f"- depends_on [[{d}]]" for d in deps)]
    return "\n".join(lines).rstrip() + "\n"


def write(factory_root: Path, modules: Iterable[Module]) -> Result:
    """Writes knowledge/code/<module>.md. Notes written by hand (without `generated_by: graphify`) are kept."""
    all_modules = list(modules)
    chosen_items = sorted(all_modules, key=lambda m: (-m.degree, m.path))[:MODULE_LIMIT]
    ids = {m.path: m.id for m in chosen_items}
    created_items = updated_items = preserved = 0
    for m in chosen_items:
        path = factory_root / "knowledge" / f"{m.id}.md"
        if path.exists():
            old_meta, _ = read_md(path)
            if old_meta.get("generated_by") != GENERATED_BY:
                preserved += 1
                continue
            updated_items += 1
        else:
            created_items += 1
        meta = {
            "kind": "module",
            "title": m.path,
            "description": m.description,
            "sources": [f"repo:{m.path}"],
            "confidence": "verified",
            "updated_at": date.today().isoformat(),
            "author": "graphify",
            "generated_by": GENERATED_BY,
        }
        write_md(path, meta, _body(m, ids))
    return Result(created_items, updated_items, preserved, len(all_modules) - len(chosen_items))


def map_code(factory_root: Path, branch: str) -> Result:
    executable = is_available()
    if not executable:
        raise GraphifyUnavailable(
            f"Graphify is not installed ({INSTALL}). Without it, the Librarian builds the code/ region "
            "with the knowledge-map-code skill."
        )
    repo = factory_root / "repo"
    if not repo.exists():
        raise GraphifyUnavailable("the factory has no clone of the target repository yet")
    return write(factory_root, graph_modules(extract(repo, branch, executable)))
