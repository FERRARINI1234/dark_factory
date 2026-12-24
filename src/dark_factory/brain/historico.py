"""Ciclo de vida do cérebro: a nota de histórico de cada spec mergeada e o aviso de cérebro vazio."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dark_factory.brain.escrita import EscritorCerebro
from dark_factory.brain.grafo import Cerebro, Grafo
from dark_factory.store.frontmatter_io import gravar_md

AVISO_CEREBRO_VAZIO = (
    "O cérebro do projeto ainda está vazio. Antes de planejar, monte-o: crie uma tarefa para a Bibliotecária "
    "(agente-base bibliotecaria; contrate uma se não houver) com a habilidade cerebro-mapear-codigo, ou faça "
    "você mesmo um mapa mínimo (MAPA, componentes, glossário) com cerebro_registrar."
)


def cerebro_vazio(grafo: Grafo) -> bool:
    """Só o MAPA (ou nada) na região do cérebro: falta o bootstrap."""
    return not any(n.regiao == "cerebro" and n.tipo != "mapa" for n in grafo.nos.values())


def objetivo_da_spec(corpo: str) -> str:
    """A seção `## Objetivo` do corpo da spec, ou o primeiro parágrafo."""
    texto = corpo.strip()
    marca = texto.find("## Objetivo")
    if marca >= 0:
        resto = texto[marca + len("## Objetivo") :].lstrip("\n")
        fim = resto.find("\n## ")
        return (resto[:fim] if fim >= 0 else resto).strip()
    return texto.split("\n\n", 1)[0].lstrip("# ").strip()


@dataclass(frozen=True, slots=True)
class Entrega:
    spec_id: str
    titulo: str
    objetivo: str
    tarefas: Sequence[str]
    arquivos: Sequence[str]
    pr_url: str | None
    marcos: Sequence[str] = ()
    """Resumo de como foi, da linha do tempo da spec: devoluções, gates, QA, revisões, travamentos e custo."""
    commits: Mapping[str, Sequence[str]] = field(default_factory=dict)
    """Tarefa → shas dos commits que a implementaram (o rastro do lineage), para achar depois onde foi feito X."""
    merge_sha: str | None = None


def _nos_tocados(grafo: Grafo, arquivos: Sequence[str]) -> list[str]:
    """Nós do cérebro cuja fonte é um dos arquivos mudados, e docs do repositório mudados."""
    mudados = set(arquivos)
    tocados: list[str] = []
    for id, n in sorted(grafo.nos.items()):
        if n.regiao == "repo":
            if any(f"repo:{a.removesuffix('.md')}" == id for a in mudados):
                tocados.append(id)
            continue
        if n.regiao != "cerebro" or n.tipo in ("mapa", "spec"):
            continue
        caminhos = {f.removeprefix("repo:").split("#", 1)[0] for f in n.fontes if f.startswith("repo:")}
        if caminhos & mudados:
            tocados.append(id)
    return tocados


def _tarefa_com_commit(tarefa: str, commits: Mapping[str, Sequence[str]]) -> str:
    """`T-01 Título` ganha o commit em que foi feita: `T-01 Título · commit abc1234def0`."""
    shas = commits.get(tarefa.split(" ", 1)[0], ())
    return f"- {tarefa}" + (" · commit " + ", ".join(f"`{s[:12]}`" for s in shas) if shas else "")


def _linha_do_pr(entrega: Entrega) -> list[str]:
    if not entrega.pr_url:
        return []
    merge = f" (merge `{entrega.merge_sha[:12]}`)" if entrega.merge_sha else ""
    return ["", f"PR: {entrega.pr_url}{merge}"]


def registrar_entrega(raiz_fabrica: Path, grafo: Grafo, entrega: Entrega) -> tuple[str, list[str]]:
    """Grava historico/<spec>.md e liga a ela, com `mudou_em`, cada nó do cérebro que a spec tocou.
    Devolve (id da nota, nós tocados)."""
    id = f"historico/{entrega.spec_id.lower()}"
    tocados = _nos_tocados(grafo, entrega.arquivos)
    linhas = [
        f"# {entrega.spec_id}: {entrega.titulo}",
        "",
        entrega.objetivo.strip() or "(sem objetivo registrado)",
        "",
        "## Tarefas",
        *(_tarefa_com_commit(t, entrega.commits) for t in entrega.tarefas),
        *_linha_do_pr(entrega),
        "",
        "## Arquivos mudados",
        *(f"- `{a}`" for a in entrega.arquivos[:200]),
    ]
    if len(entrega.arquivos) > 200:
        linhas.append(f"- … e mais {len(entrega.arquivos) - 200}")
    if entrega.marcos:
        linhas += ["", "## Como foi", *(f"- {m}" for m in entrega.marcos)]
    if tocados:
        linhas += ["", "## Nós tocados", *(f"- [[{t}]]" for t in tocados)]
    meta = {
        "tipo": "spec",
        "titulo": f"{entrega.spec_id}: {entrega.titulo}",
        "descricao": (entrega.objetivo.strip().splitlines() or [entrega.titulo])[0][:200],
        "fontes": [f"spec:{entrega.spec_id}", *([entrega.pr_url] if entrega.pr_url else [])],
        "atualizado_em": date.today().isoformat(),
        "autor": "dark_factory",
    }
    escritor = EscritorCerebro(raiz_fabrica)
    gravar_md(escritor.caminho(id), meta, "\n".join(linhas) + "\n")
    grafo_novo = Cerebro(raiz_fabrica).recarregar()
    for no in tocados:
        if grafo_novo.nos[no].regiao == "cerebro":
            escritor.ligar(grafo_novo, no, "mudou_em", id)
    return id, tocados
