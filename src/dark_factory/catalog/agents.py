from __future__ import annotations

import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import frontmatter

from dark_factory.domain.models import Fabrica, Persona, slugify
from dark_factory.store.frontmatter_io import gravar_md

PASTA_EMBUTIDOS = Path(__file__).parent / "embutidos"
"""Agentes-base que vêm com a fábrica (ex.: bibliotecaria). Os de mesmo nome na fábrica ou nos catálogos ganham."""


class AgenteNaoEncontrado(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class AgenteBase:
    nome: str
    caminho: Path
    origem: str
    descricao: str
    corpo: str

    @property
    def texto(self) -> str:
        return self.caminho.read_text(encoding="utf-8")


def _ler_agente(arq: Path, origem: str) -> AgenteBase | None:
    try:
        post = frontmatter.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    nome = post.metadata.get("name") or post.metadata.get("nome")
    if not nome:
        return None
    descricao = str(post.metadata.get("description") or post.metadata.get("descricao") or "").strip()
    return AgenteBase(str(nome), arq, origem, descricao, post.content)


class Catalogo:
    """Agentes-base vindos das pastas do FACTORY.md, da pasta agentes/ da fábrica ou de um .md avulso."""

    def __init__(self, fabrica: Fabrica) -> None:
        self.fabrica = fabrica

    @property
    def pasta_fabrica(self) -> Path:
        return self.fabrica.raiz / "agentes"

    def _fontes(self) -> Iterable[tuple[Path, str]]:
        yield self.pasta_fabrica, "fábrica (agentes/)"
        for cat in self.fabrica.catalogos_agentes:
            yield Path(cat.caminho).expanduser(), f"catálogo {cat.provedor.value} ({cat.caminho})"
        yield PASTA_EMBUTIDOS, "embutido (dark_factory)"

    def listar(self) -> list[AgenteBase]:
        vistos: dict[str, AgenteBase] = {}
        for pasta, origem in self._fontes():
            if not pasta.is_dir():
                continue
            for arq in sorted(pasta.rglob("*.md")):
                agente = _ler_agente(arq, origem)
                if agente and agente.nome not in vistos:
                    vistos[agente.nome] = agente
        return sorted(vistos.values(), key=lambda a: a.nome)

    def resolver(self, referencia: str) -> AgenteBase:
        """Aceita o nome de um agente do catálogo ou o caminho de um .md."""
        caminho = Path(referencia).expanduser()
        if referencia.endswith(".md") and caminho.is_file():
            agente = _ler_agente(caminho, f"arquivo ({caminho})")
            if agente:
                return agente
            return AgenteBase(caminho.stem, caminho, f"arquivo ({caminho})", "", caminho.read_text(encoding="utf-8"))
        for agente in self.listar():
            if agente.nome == referencia:
                return agente
        raise AgenteNaoEncontrado(referencia)

    @staticmethod
    def usado_por(agente: AgenteBase, personas: Iterable[Persona]) -> list[Persona]:
        return [p for p in personas if p.agente_base in (agente.nome, str(agente.caminho))]

    def salvar_texto(self, agente: AgenteBase, texto: str) -> AgenteBase:
        frontmatter.loads(texto)
        agente.caminho.write_text(texto, encoding="utf-8")
        return self.resolver(str(agente.caminho)) if agente.caminho.suffix == ".md" else agente

    def duplicar(self, agente: AgenteBase, sufixo: str) -> AgenteBase:
        novo_nome = f"{agente.nome}-{slugify(sufixo)}"
        post = frontmatter.loads(agente.texto)
        meta = dict(post.metadata)
        meta["name"] = novo_nome
        destino = self.pasta_fabrica / f"{novo_nome}.md"
        gravar_md(destino, meta, post.content)
        return self.resolver(str(destino))

    def importar(self, arquivo: Path) -> AgenteBase:
        destino = self.pasta_fabrica / arquivo.name
        self.pasta_fabrica.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(arquivo, destino)
        return self.resolver(str(destino))
