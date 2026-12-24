"""Integração opcional com o Graphify (https://github.com/graphify-labs/graphify): monta a região `codigo/`
do cérebro a partir do grafo de código dele, uma nota por módulo, com `depende_de` entre módulos.

Sem o Graphify instalado nada muda: a região `codigo/` é escrita pela Bibliotecária (cerebro-mapear-codigo).
Só o modo `--code-only` é usado (AST local, sem LLM nem chave de API).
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
from dark_factory.store.frontmatter_io import gravar_md, ler_md

EXECUTAVEL = "graphify"
GERADO_POR = "graphify"
LIMITE_MODULOS = 400
RELACOES_DE_DEPENDENCIA = {"imports", "imports_from", "calls", "uses", "inherits", "references", "indirect_call"}
INSTALAR = "uv tool install graphifyy"


class GraphifyIndisponivel(RuntimeError):
    pass


@dataclass
class Modulo:
    caminho: str
    docstring: str = ""
    define: list[str] = field(default_factory=list)
    depende: set[str] = field(default_factory=set)
    grau: int = 0

    @property
    def id(self) -> str:
        return "codigo/" + slugify(self.caminho.rsplit(".", 1)[0].replace("/", "-"))[:80]

    @property
    def descricao(self) -> str:
        if self.docstring:
            return self.docstring.split("\n", 1)[0][:200]
        return ("Define " + ", ".join(self.define[:6])) if self.define else f"Módulo {self.caminho}."


@dataclass(frozen=True, slots=True)
class Resultado:
    criadas: int
    atualizadas: int
    preservadas: int
    cortados: int

    def texto(self) -> str:
        partes = [f"{self.criadas} nota(s) de módulo criada(s)", f"{self.atualizadas} atualizada(s)"]
        if self.preservadas:
            partes.append(f"{self.preservadas} preservada(s) por terem sido escritas à mão")
        if self.cortados:
            partes.append(f"{self.cortados} módulo(s) pouco ligados ficaram de fora (limite {LIMITE_MODULOS})")
        return "Graphify: " + ", ".join(partes) + "."


def disponivel() -> str | None:
    return shutil.which(EXECUTAVEL)


def _linha(no: dict[str, Any]) -> int:
    texto = str(no.get("source_location") or "L0").lstrip("L").split("-", 1)[0]
    return int(texto) if texto.isdigit() else 0


def _publico(rotulo: str) -> bool:
    """Classes e funções de módulo; métodos (`.x()`) e privados (`_x`) ficam de fora da lista."""
    return bool(rotulo) and not rotulo.startswith((".", "_"))


def modulos_do_grafo(dados: dict[str, Any]) -> list[Modulo]:
    """Agrega o grafo de funções e classes do Graphify em módulos (um por arquivo-fonte)."""
    arquivo_do_no: dict[str, str] = {}
    modulos: dict[str, Modulo] = {}
    docstrings: dict[str, tuple[int, str]] = {}
    for no in dados.get("nodes", []):
        arquivo = no.get("source_file")
        if not arquivo:
            continue
        arquivo_do_no[str(no["id"])] = arquivo
        m = modulos.setdefault(arquivo, Modulo(arquivo))
        rotulo = str(no.get("label") or "")
        if no.get("file_type") == "rationale":
            linha = _linha(no)
            if arquivo not in docstrings or linha < docstrings[arquivo][0]:
                docstrings[arquivo] = (linha, rotulo)
        elif no.get("file_type") == "code" and _publico(rotulo) and rotulo != Path(arquivo).name:
            m.define.append(rotulo)
    for arquivo, (_, texto) in docstrings.items():
        modulos[arquivo].docstring = texto
    for m in modulos.values():
        m.define.sort(key=lambda r: (r.endswith(")"), r.lower()))
    for aresta in dados.get("links", dados.get("edges", [])):
        if aresta.get("relation") not in RELACOES_DE_DEPENDENCIA:
            continue
        de, para = arquivo_do_no.get(str(aresta.get("source"))), arquivo_do_no.get(str(aresta.get("target")))
        if de and para and de != para:
            if para not in modulos[de].depende:
                modulos[de].grau += 1
                modulos[para].grau += 1
            modulos[de].depende.add(para)
    return sorted(modulos.values(), key=lambda m: m.caminho)


def extrair(repo_bare: Path, branch: str, executavel: str, timeout_s: int = 900) -> dict[str, Any]:
    """Exporta a branch base do clone (git archive), roda o Graphify --code-only e devolve o graph.json."""
    with tempfile.TemporaryDirectory(prefix="df-graphify-") as tmp:
        alvo = Path(tmp) / "alvo"
        alvo.mkdir()
        tar = subprocess.run(["git", "-C", str(repo_bare), "archive", branch], capture_output=True, check=False)
        if tar.returncode != 0:
            raise GraphifyIndisponivel(f"não consegui exportar {branch}: {tar.stderr.decode(errors='replace')}")
        with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as arq:
            arq.extractall(alvo, filter="data")
        saida = Path(tmp) / "saida"
        r = subprocess.run(
            [executavel, "extract", str(alvo), "--code-only", "--out", str(saida)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        grafo = saida / "graphify-out" / "graph.json"
        if r.returncode != 0 or not grafo.exists():
            raise GraphifyIndisponivel(f"o Graphify falhou ({r.returncode}): {(r.stderr or r.stdout)[-800:]}")
        dados: dict[str, Any] = json.loads(grafo.read_text(encoding="utf-8"))
        return dados


def _corpo(m: Modulo, ids: dict[str, str]) -> str:
    linhas = [f"# {m.caminho}", ""]
    if m.docstring:
        linhas += [m.docstring, ""]
    if m.define:
        linhas += ["## Define", *(f"- `{d}`" for d in m.define[:40]), ""]
    deps = sorted(ids[d] for d in m.depende if d in ids)
    if deps:
        linhas += ["## Relações", *(f"- depende_de [[{d}]]" for d in deps)]
    return "\n".join(linhas).rstrip() + "\n"


def gravar(raiz_fabrica: Path, modulos: Iterable[Modulo]) -> Resultado:
    """Grava cerebro/codigo/<módulo>.md. Notas escritas à mão (sem `gerado_por: graphify`) são preservadas."""
    todos = list(modulos)
    escolhidos = sorted(todos, key=lambda m: (-m.grau, m.caminho))[:LIMITE_MODULOS]
    ids = {m.caminho: m.id for m in escolhidos}
    criadas = atualizadas = preservadas = 0
    for m in escolhidos:
        caminho = raiz_fabrica / "cerebro" / f"{m.id}.md"
        if caminho.exists():
            meta_antiga, _ = ler_md(caminho)
            if meta_antiga.get("gerado_por") != GERADO_POR:
                preservadas += 1
                continue
            atualizadas += 1
        else:
            criadas += 1
        meta = {
            "tipo": "modulo",
            "titulo": m.caminho,
            "descricao": m.descricao,
            "fontes": [f"repo:{m.caminho}"],
            "confianca": "verificada",
            "atualizado_em": date.today().isoformat(),
            "autor": "graphify",
            "gerado_por": GERADO_POR,
        }
        gravar_md(caminho, meta, _corpo(m, ids))
    return Resultado(criadas, atualizadas, preservadas, len(todos) - len(escolhidos))


def mapear_codigo(raiz_fabrica: Path, branch: str) -> Resultado:
    executavel = disponivel()
    if not executavel:
        raise GraphifyIndisponivel(
            f"O Graphify não está instalado ({INSTALAR}). Sem ele, a região codigo/ é montada pela "
            "Bibliotecária com a habilidade cerebro-mapear-codigo."
        )
    repo = raiz_fabrica / "repo"
    if not repo.exists():
        raise GraphifyIndisponivel("a fábrica ainda não tem o clone do repositório alvo")
    return gravar(raiz_fabrica, modulos_do_grafo(extrair(repo, branch, executavel)))
