"""Uma nota do cérebro: um `.md` com frontmatter, corpo e uma seção `## Relações` de links tipados."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from dark_factory.store.frontmatter_io import ler_md_texto

LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
RELACAO = re.compile(r"^\s*[-*]\s*([a-z_]+)\s+\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
SECAO_RELACOES = re.compile(r"^##\s+Rela[çc][õo]es\s*$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Relacao:
    tipo: str
    alvo: str


@dataclass(frozen=True, slots=True)
class Nota:
    """`id` é o caminho sem `.md`, com o prefixo da região quando ela é externa (`kb:dax/...`, `repo:docs/...`)."""

    id: str
    regiao: str
    tipo: str
    titulo: str
    descricao: str
    corpo: str
    tags: tuple[str, ...] = ()
    fontes: tuple[str, ...] = ()
    confianca: str = "verificada"
    atualizado_em: str | None = None
    autor: str | None = None
    relacoes: tuple[Relacao, ...] = field(default_factory=tuple)

    @property
    def somente_leitura(self) -> bool:
        return self.regiao != "cerebro"


def _lista(valor: object) -> tuple[str, ...]:
    if valor is None:
        return ()
    if isinstance(valor, str):
        return (valor,)
    if isinstance(valor, list | tuple):
        return tuple(str(v) for v in valor)
    return (str(valor),)


def _titulo_do_corpo(corpo: str, padrao: str) -> str:
    for linha in corpo.splitlines():
        if linha.startswith("# "):
            return linha[2:].strip()
    return padrao


def _primeiro_paragrafo(corpo: str) -> str:
    for bloco in re.split(r"\n\s*\n", corpo):
        texto = " ".join(linha.strip() for linha in bloco.splitlines() if not linha.lstrip().startswith("#")).strip()
        if texto and not texto.startswith(("-", "*", "|", "```")):
            return texto[:200]
    return ""


def _relacoes(corpo: str) -> tuple[Relacao, ...]:
    """Linhas `- tipo [[alvo]]` na seção de relações são tipadas; qualquer outro `[[link]]` vira `menciona`."""
    tipadas: list[Relacao] = []
    secao = SECAO_RELACOES.search(corpo)
    texto_livre = corpo
    if secao:
        fim = re.search(r"^##\s", corpo[secao.end() :], re.MULTILINE)
        bloco = corpo[secao.end() : secao.end() + fim.start()] if fim else corpo[secao.end() :]
        texto_livre = corpo[: secao.start()] + (corpo[secao.end() + fim.start() :] if fim else "")
        for linha in bloco.splitlines():
            if m := RELACAO.match(linha):
                tipadas.append(Relacao(m.group(1), m.group(2).strip()))
    soltas = [Relacao("menciona", m.group(1).strip()) for m in LINK.finditer(texto_livre)]
    vistas: set[tuple[str, str]] = set()
    todas: list[Relacao] = []
    for r in [*tipadas, *soltas]:
        if (r.tipo, r.alvo) not in vistas:
            vistas.add((r.tipo, r.alvo))
            todas.append(r)
    return tuple(todas)


def ler_nota(texto: str, id: str, regiao: str = "cerebro", tipo_padrao: str = "nota") -> Nota:
    meta, corpo = ler_md_texto(texto)
    nome = id.rsplit("/", 1)[-1]
    titulo = str(meta.get("titulo") or meta.get("title") or _titulo_do_corpo(corpo, nome))
    descricao = str(meta.get("descricao") or meta.get("description") or _primeiro_paragrafo(corpo))
    atualizado = meta.get("atualizado_em") or meta.get("data")
    return Nota(
        id=id,
        regiao=regiao,
        tipo=str(meta.get("tipo") or tipo_padrao),
        titulo=titulo,
        descricao=descricao,
        corpo=corpo,
        tags=_lista(meta.get("tags")),
        fontes=_lista(meta.get("fontes")),
        confianca=str(meta.get("confianca") or "verificada"),
        atualizado_em=str(atualizado) if atualizado else None,
        autor=str(meta["autor"]) if meta.get("autor") else None,
        relacoes=_relacoes(corpo),
    )
