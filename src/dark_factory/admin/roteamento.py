"""Para qual fábrica vai uma demanda, quando ninguém disse: a citada, a da pasta atual, a única; senão, pergunta."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from dark_factory.admin.fabricas import resolver_fabrica
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore


class FabricaAmbigua(LookupError):
    """Mais de uma fábrica serve (ou nenhuma): quem chamou pergunta ao usuário, listando `candidatas`."""

    def __init__(self, candidatas: list[FactoryStore]) -> None:
        super().__init__("mais de uma fábrica pode receber a demanda" if candidatas else "nenhuma fábrica registrada")
        self.candidatas = candidatas


def registradas() -> list[FactoryStore]:
    return [FactoryStore(p) for p in registry.carregar().fabricas if (p / "FACTORY.md").exists()]


def _normalizar(url: str) -> str:
    """git@github.com:a/b.git e https://github.com/a/b viram github.com/a/b; caminhos locais ficam absolutos."""
    if Path(url).expanduser().exists():
        return str(Path(url).expanduser().resolve())
    sem_esquema = re.sub(r"^(?:\w+://)?(?:[^@/]+@)?", "", url.strip()).replace(":", "/", 1)
    return sem_esquema.removesuffix("/").removesuffix(".git").lower()


def _origem_da_pasta(pasta: Path) -> set[str]:
    """A raiz do git da pasta e o remoto origin dela, normalizados."""
    alvos = set()
    for args in (["rev-parse", "--show-toplevel"], ["remote", "get-url", "origin"]):
        saida = subprocess.run(["git", "-C", str(pasta), *args], capture_output=True, text=True, check=False)
        if saida.returncode == 0 and saida.stdout.strip():
            alvos.add(_normalizar(saida.stdout.strip()))
    return alvos


def citadas(texto: str, candidatas: list[FactoryStore]) -> list[FactoryStore]:
    return [
        s
        for s in candidatas
        if re.search(rf"(?<!\w){re.escape(s.carregar_fabrica().nome)}(?!\w)", texto, re.IGNORECASE)
    ]


def da_pasta(pasta: Path, candidatas: list[FactoryStore]) -> list[FactoryStore]:
    """A fábrica cuja pasta contém `pasta`, ou cujo repositório alvo é o git de `pasta`."""
    pasta = pasta.resolve()
    dentro = [s for s in candidatas if pasta.is_relative_to(s.raiz.resolve())]
    if dentro:
        return dentro
    origem = _origem_da_pasta(pasta)
    return [s for s in candidatas if _normalizar(s.carregar_fabrica().repo_alvo) in origem]


def resolver_destino(texto: str, referencia: str | None, pasta: Path) -> FactoryStore:
    """1. a fábrica informada; 2. a citada no texto; 3. a da pasta atual; 4. a única registrada.
    Fora disso, `FabricaAmbigua` com as opções."""
    if referencia:
        return resolver_fabrica(referencia)
    todas = registradas()
    if len(achadas := citadas(texto, todas)) == 1:
        return achadas[0]
    if len(achadas := da_pasta(pasta, todas)) == 1:
        return achadas[0]
    if len(todas) == 1:
        return todas[0]
    raise FabricaAmbigua(todas)
