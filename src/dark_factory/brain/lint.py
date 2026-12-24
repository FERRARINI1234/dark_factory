"""Saúde do cérebro: o que bloqueia (erros) e o que pede curadoria (lacunas)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dark_factory.brain.grafo import Grafo
from dark_factory.brain.taxonomia import CONFIANCAS, RELACOES, TIPOS


@dataclass
class Relatorio:
    erros: list[str] = field(default_factory=list)
    """Bloqueiam o gate: link quebrado, tipo, confiança ou relação fora do vocabulário."""
    orfaos: list[str] = field(default_factory=list)
    a_confirmar: list[str] = field(default_factory=list)
    contradicoes: list[str] = field(default_factory=list)
    vencidas: list[str] = field(default_factory=list)
    sem_descricao: list[str] = field(default_factory=list)

    @property
    def limpo(self) -> bool:
        return not self.erros

    @property
    def lacunas(self) -> int:
        return sum(
            len(x) for x in (self.orfaos, self.a_confirmar, self.contradicoes, self.vencidas, self.sem_descricao)
        )

    def texto(self) -> str:
        secoes = [
            ("Erros (bloqueiam o gate)", self.erros),
            ("Contradições (decidir com o dono)", self.contradicoes),
            ("Fonte mudou depois da nota (revisar)", self.vencidas),
            ("A confirmar", self.a_confirmar),
            ("Órfãs (sem nenhuma ligação)", self.orfaos),
            ("Sem descrição", self.sem_descricao),
        ]
        partes = [f"## {titulo}\n" + "\n".join(f"- {i}" for i in itens) for titulo, itens in secoes if itens]
        return "\n\n".join(partes) if partes else "Cérebro limpo: nenhum erro e nenhuma lacuna."


def _ultima_mudanca(repo_bare: Path, branch: str, caminho: str) -> str | None:
    r = subprocess.run(
        ["git", "-C", str(repo_bare), "log", "-1", "--format=%cs", branch, "--", caminho],
        capture_output=True,
        text=True,
        check=False,
    )
    return r.stdout.strip() or None


def verificar(grafo: Grafo, repo_bare: Path | None = None, branch: str = "main") -> Relatorio:
    r = Relatorio()
    for q in grafo.quebrados:
        if grafo.nos[q.origem].regiao == "cerebro":
            r.erros.append(f"`{q.origem}`: link quebrado {q.tipo} [[{q.alvo}]]")
    for id, n in sorted(grafo.nos.items()):
        if n.regiao != "cerebro":
            continue
        if n.tipo not in TIPOS:
            r.erros.append(f"`{id}`: tipo '{n.tipo}' fora do vocabulário")
        if n.confianca not in CONFIANCAS:
            r.erros.append(f"`{id}`: confianca '{n.confianca}' fora do vocabulário")
        for rel in n.relacoes:
            if rel.tipo not in RELACOES:
                r.erros.append(f"`{id}`: relação '{rel.tipo}' fora do vocabulário")
        if n.confianca == "a_confirmar":
            r.a_confirmar.append(f"`{id}` {n.titulo}")
        if not n.descricao and n.tipo != "mapa":
            r.sem_descricao.append(f"`{id}`")
        for a in grafo.saida.get(id, ()):
            if a.tipo == "contradiz":
                r.contradicoes.append(f"`{id}` contradiz `{a.destino}`")
        if repo_bare is not None and n.atualizado_em:
            for fonte in n.fontes:
                if fonte.startswith("repo:"):
                    caminho = fonte.removeprefix("repo:").split("#", 1)[0]
                    mudou = _ultima_mudanca(repo_bare, branch, caminho)
                    if mudou and mudou > n.atualizado_em[:10]:
                        r.vencidas.append(f"`{id}`: {caminho} mudou em {mudou}, nota de {n.atualizado_em[:10]}")
    r.orfaos = [f"`{i}`" for i in grafo.orfaos()]
    return r
