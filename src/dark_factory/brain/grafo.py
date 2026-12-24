"""O cérebro em memória: nós (notas) e arestas (relações), com backlinks e links quebrados."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from dark_factory.brain import fontes
from dark_factory.brain.fontes import Documento
from dark_factory.brain.nota import Nota, ler_nota


@dataclass(frozen=True, slots=True)
class Aresta:
    origem: str
    tipo: str
    destino: str


@dataclass(frozen=True, slots=True)
class LinkQuebrado:
    origem: str
    tipo: str
    alvo: str


@dataclass
class Grafo:
    nos: dict[str, Nota] = field(default_factory=dict)
    saida: dict[str, list[Aresta]] = field(default_factory=lambda: defaultdict(list))
    entrada: dict[str, list[Aresta]] = field(default_factory=lambda: defaultdict(list))
    quebrados: list[LinkQuebrado] = field(default_factory=list)

    @classmethod
    def montar(cls, notas: Iterable[Nota]) -> Grafo:
        g = cls()
        g.nos = {n.id: n for n in notas}
        resolver = _Resolvedor(g.nos)
        for nota in g.nos.values():
            for rel in nota.relacoes:
                destino = resolver.resolver(rel.alvo, nota)
                if destino is None:
                    g.quebrados.append(LinkQuebrado(nota.id, rel.tipo, rel.alvo))
                elif destino != nota.id:
                    aresta = Aresta(nota.id, rel.tipo, destino)
                    g.saida[nota.id].append(aresta)
                    g.entrada[destino].append(aresta)
        return g

    def resolver(self, alvo: str) -> str | None:
        return _Resolvedor(self.nos).resolver(alvo, None)

    def grau(self, id: str) -> int:
        return len(self.saida.get(id, ())) + len(self.entrada.get(id, ()))

    def orfaos(self) -> list[str]:
        """Notas do cérebro sem nenhuma ligação (os mapas ficam de fora: são raízes)."""
        return sorted(
            i for i, n in self.nos.items() if n.regiao == "cerebro" and n.tipo != "mapa" and self.grau(i) == 0
        )


class _Resolvedor:
    """`[[negocio/regras/RN-0001]]` (caminho), `[[RN-0001]]` (nome, se único), `[[kb:dax/x]]`, `[[repo:docs/y]]`."""

    def __init__(self, nos: dict[str, Nota]) -> None:
        self.nos = nos
        self.minusculo = {i.lower(): i for i in nos}
        self.por_nome: dict[str, list[str]] = defaultdict(list)
        for i in nos:
            self.por_nome[i.rsplit("/", 1)[-1].lower()].append(i)

    def resolver(self, alvo: str, origem: Nota | None) -> str | None:
        alvo = alvo.strip().removesuffix(".md").strip("/")
        if alvo in self.nos:
            return alvo
        if (exato := self.minusculo.get(alvo.lower())) is not None:
            return exato
        if origem is not None and origem.regiao.startswith("kb:") and ":" not in alvo:
            relativo = f"{origem.regiao}/{alvo}"
            if (no_kb := self.minusculo.get(relativo.lower())) is not None:
                return no_kb
        if ":" not in alvo and "/" not in alvo:
            candidatos = self.por_nome.get(alvo.lower(), [])
            if len(candidatos) == 1:
                return candidatos[0]
        return None


class Cerebro:
    """Carrega as fontes e mantém o grafo atualizado. Relê só os arquivos que mudaram (mtime) e só
    relê o repositório alvo quando o commit da branch base muda."""

    def __init__(self, raiz_fabrica: Path, kbs_externas: Iterable[str] = (), branch_base: str = "main") -> None:
        self.raiz = raiz_fabrica
        self.kbs = tuple(Path(k).expanduser() for k in kbs_externas)
        self.branch_base = branch_base
        self._cache: dict[str, tuple[float, Nota]] = {}
        self._repo_commit = ""
        self._repo_notas: list[Nota] = []
        self._assinatura: tuple[object, ...] | None = None
        self.grafo = Grafo()

    def _nota(self, doc: Documento) -> Nota:
        nota = ler_nota(doc.texto, doc.id, doc.regiao, doc.tipo_padrao)
        if doc.descricao:
            nota = replace(nota, descricao=doc.descricao)
        return nota

    def _do_disco(self, docs: Iterable[Documento]) -> list[Nota]:
        notas = []
        for doc in docs:
            mtime = doc.caminho.stat().st_mtime if doc.caminho else 0.0
            em_cache = self._cache.get(doc.id)
            if em_cache is None or em_cache[0] != mtime:
                em_cache = (mtime, self._nota(doc))
                self._cache[doc.id] = em_cache
            notas.append(em_cache[1])
        return notas

    def _do_repo(self) -> list[Nota]:
        commit, docs = fontes.do_repo(self.raiz / "repo", self.branch_base)
        if commit != self._repo_commit:
            self._repo_commit = commit
            self._repo_notas = [self._nota(d) for d in docs]
        return self._repo_notas

    def recarregar(self) -> Grafo:
        """Relê as fontes; se nada mudou (mesmos arquivos, mesmos mtimes, mesmo commit do alvo), devolve o
        mesmo grafo sem remontar."""
        docs: list[Documento] = [*fontes.do_cerebro(self.raiz), *fontes.das_personas(self.raiz)]
        for kb in self.kbs:
            if kb.is_dir():
                docs.extend(fontes.da_kb(kb))
        notas = self._do_disco(docs)
        repo = self._do_repo()
        assinatura = (self._repo_commit, *((d.id, self._cache[d.id][0]) for d in docs))
        if assinatura == self._assinatura:
            return self.grafo
        vivos = {d.id for d in docs}
        self._cache = {k: v for k, v in self._cache.items() if k in vivos}
        self._assinatura = assinatura
        self.grafo = Grafo.montar([*notas, *repo])
        return self.grafo
