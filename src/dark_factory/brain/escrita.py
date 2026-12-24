"""Escrita no cérebro: registrar e atualizar notas, ligar nós e promover uma nota para uma KB comum."""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from dark_factory.brain.grafo import Grafo
from dark_factory.brain.nota import LINK, SECAO_RELACOES
from dark_factory.brain.taxonomia import CONFIANCAS, PASTA_POR_TIPO, RELACOES, TIPOS
from dark_factory.domain.models import slugify
from dark_factory.store.frontmatter_io import gravar_md, ler_md


class EscritaInvalida(ValueError):
    """O pedido de escrita não respeita o vocabulário ou aponta para o que não existe."""


def _validar(tipo: str, relacoes: Sequence[tuple[str, str]], confianca: str) -> None:
    if tipo not in TIPOS:
        raise EscritaInvalida(f"tipo '{tipo}' não existe. Use um de: {', '.join(sorted(TIPOS))}.")
    if confianca not in CONFIANCAS:
        raise EscritaInvalida(f"confianca deve ser uma de: {', '.join(sorted(CONFIANCAS))}.")
    for rel, _ in relacoes:
        if rel not in RELACOES:
            raise EscritaInvalida(f"relação '{rel}' não existe. Use uma de: {', '.join(sorted(RELACOES))}.")


def _resolver_alvos(grafo: Grafo, relacoes: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    resolvidas = []
    for rel, alvo in relacoes:
        destino = grafo.resolver(alvo)
        if destino is None:
            raise EscritaInvalida(f"'{alvo}' não existe no cérebro. Busque o nó certo antes de ligar, ou crie-o.")
        resolvidas.append((rel, destino))
    return resolvidas


def _secao_relacoes(relacoes: Sequence[tuple[str, str]]) -> str:
    return "## Relações\n" + "".join(f"- {r} [[{a}]]\n" for r, a in relacoes)


def _sem_secao_relacoes(corpo: str) -> tuple[str, list[str]]:
    """Separa o corpo das linhas da seção de relações (que é reescrita)."""
    secao = SECAO_RELACOES.search(corpo)
    if not secao:
        return corpo.rstrip(), []
    resto = corpo[secao.end() :]
    fim = re.search(r"^##\s", resto, re.MULTILINE)
    bloco = resto[: fim.start()] if fim else resto
    depois = resto[fim.start() :] if fim else ""
    linhas = [ln.strip() for ln in bloco.splitlines() if ln.strip().startswith(("-", "*"))]
    return (corpo[: secao.start()].rstrip() + ("\n\n" + depois.strip() if depois.strip() else "")).rstrip(), linhas


class EscritorCerebro:
    def __init__(self, raiz_fabrica: Path) -> None:
        self.base = raiz_fabrica / "cerebro"

    def caminho(self, id: str) -> Path:
        return self.base / f"{id}.md"

    def id_para(self, tipo: str, titulo: str) -> str:
        pasta = PASTA_POR_TIPO[tipo]
        nome = "MAPA" if tipo == "mapa" else slugify(titulo)[:60]
        return f"{pasta}/{nome}" if pasta else nome

    def registrar(
        self,
        grafo: Grafo,
        *,
        autor: str,
        tipo: str,
        titulo: str,
        descricao: str,
        corpo: str = "",
        relacoes: Sequence[tuple[str, str]] = (),
        fontes: Sequence[str] = (),
        tags: Sequence[str] = (),
        confianca: str = "verificada",
        id: str | None = None,
    ) -> tuple[str, bool]:
        """Cria a nota (ou atualiza, se `id` existe ou o título cai no mesmo arquivo). Devolve (id, criada)."""
        _validar(tipo, relacoes, confianca)
        alvo = id or self.id_para(tipo, titulo)
        no = grafo.nos.get(alvo)
        if no is not None and no.somente_leitura:
            raise EscritaInvalida(f"'{alvo}' é de uma região só leitura ({no.regiao}).")
        resolvidas = _resolver_alvos(grafo, relacoes)
        caminho = self.caminho(alvo)
        criada = not caminho.exists()
        antigas: list[str] = []
        if not criada:
            _, corpo_antigo = ler_md(caminho)
            _, antigas = _sem_secao_relacoes(corpo_antigo)
            corpo = corpo or _sem_secao_relacoes(corpo_antigo)[0]
        novas = [f"- {r} [[{a}]]" for r, a in resolvidas]
        linhas = antigas + [n for n in novas if n not in antigas]
        meta = {
            "tipo": tipo,
            "titulo": titulo,
            "descricao": descricao.strip().splitlines()[0] if descricao.strip() else "",
            "tags": list(tags),
            "fontes": list(fontes),
            "confianca": confianca,
            "atualizado_em": date.today().isoformat(),
            "autor": autor,
        }
        texto = corpo.strip() or f"# {titulo}"
        if linhas:
            texto += "\n\n## Relações\n" + "\n".join(linhas)
        gravar_md(caminho, meta, texto + "\n")
        return alvo, criada

    def ligar(self, grafo: Grafo, de: str, relacao: str, ate: str) -> str:
        _validar("nota", [(relacao, ate)], "verificada")
        origem = grafo.resolver(de)
        if origem is None:
            raise EscritaInvalida(f"'{de}' não existe no cérebro.")
        if grafo.nos[origem].somente_leitura:
            raise EscritaInvalida(f"'{origem}' é de uma região só leitura; ligue a partir de uma nota do cérebro.")
        ((_, destino),) = _resolver_alvos(grafo, [(relacao, ate)])
        caminho = self.caminho(origem)
        meta, corpo = ler_md(caminho)
        sem, linhas = _sem_secao_relacoes(corpo)
        nova = f"- {relacao} [[{destino}]]"
        if nova not in linhas:
            linhas.append(nova)
        meta["atualizado_em"] = date.today().isoformat()
        gravar_md(caminho, meta, sem + "\n\n## Relações\n" + "\n".join(linhas) + "\n")
        return f"{origem} {relacao} {destino}"

    def promover(self, grafo: Grafo, id: str, kb: Path) -> str:
        """Move a nota para a KB comum `kb` e reescreve os links do cérebro para `[[kb:<nome>/...]]`."""
        origem = grafo.resolver(id)
        if origem is None or grafo.nos[origem].regiao != "cerebro":
            raise EscritaInvalida(f"'{id}' não é uma nota do cérebro desta fábrica.")
        nome_kb = kb.name.strip().lower().replace(" ", "-")
        destino_rel = origem.rsplit("/", 1)[-1] if "/" in origem else origem
        destino = kb / f"{destino_rel}.md"
        if destino.exists():
            raise EscritaInvalida(f"Já existe {destino_rel}.md em {kb}.")
        novo_id = f"kb:{nome_kb}/{destino_rel}"
        kb.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.caminho(origem)), destino)
        nomes_antigos = {origem.lower(), origem.rsplit("/", 1)[-1].lower()}
        for arq in self.base.rglob("*.md"):
            texto = arq.read_text("utf-8")

            def trocar(m: re.Match[str]) -> str:
                return f"[[{novo_id}]]" if m.group(1).strip().lower() in nomes_antigos else m.group(0)

            novo = LINK.sub(trocar, texto)
            if novo != texto:
                arq.write_text(novo, encoding="utf-8")
        return novo_id
