"""Navegação no cérebro: busca (BM25 com peso da centralidade), vizinhos, caminho e pacote de contexto."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass

from dark_factory.brain.grafo import Aresta, Grafo
from dark_factory.brain.nota import Nota

PALAVRAS_VAZIAS = frozenset(
    [
        "a",
        "o",
        "as",
        "os",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "e",
        "em",
        "no",
        "na",
        "nos",
        "nas",
        "um",
        "uma",
        "para",
        "por",
        "com",
        "que",
        "se",
        "ao",
        "aos",
        "como",
        "mais",
        "ou",
        "the",
        "of",
        "and",
        "to",
        "in",
        "for",
        "on",
        "with",
        "is",
        "are",
        "be",
        "by",
        "an",
        "at",
        "or",
        "as",
        "it",
        "this",
        "that",
        "from",
    ]
)
PESOS = {"titulo": 3, "descricao": 2, "tags": 2, "corpo": 1}
K1, B = 1.4, 0.75
CARACTERES_POR_TOKEN = 4


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sem_acento.lower()


def _singular(termo: str) -> str:
    """Plural simples (pt e en): clientes → cliente, pedidos → pedido. Basta para casar singular com plural."""
    if len(termo) > 4 and termo.endswith("es") and termo[-3] in "rlzs":
        return termo[:-2]
    if len(termo) > 3 and termo.endswith("s") and not termo.endswith("ss"):
        return termo[:-1]
    return termo


def termos(texto: str) -> list[str]:
    brutos = re.findall(r"[a-z0-9_]+", normalizar(texto))
    return [_singular(t) for t in brutos if len(t) > 1 and t not in PALAVRAS_VAZIAS]


def _termos_da_nota(n: Nota) -> list[str]:
    partes = {"titulo": n.titulo, "descricao": n.descricao, "tags": " ".join(n.tags), "corpo": n.corpo}
    saida: list[str] = []
    for campo, texto in partes.items():
        saida.extend(termos(texto) * PESOS[campo])
    saida.extend(termos(n.id.replace("/", " ").replace("-", " ")))
    return saida


@dataclass(frozen=True, slots=True)
class Achado:
    id: str
    titulo: str
    tipo: str
    regiao: str
    descricao: str
    pontos: float
    trecho: str


class Indice:
    """Índice BM25 de um grafo. Monte de novo quando o grafo mudar (é barato)."""

    def __init__(self, grafo: Grafo) -> None:
        self.grafo = grafo
        self.freq: dict[str, Counter[str]] = {i: Counter(_termos_da_nota(n)) for i, n in grafo.nos.items()}
        self.tamanho = {i: sum(c.values()) for i, c in self.freq.items()}
        self.media = (sum(self.tamanho.values()) / len(self.tamanho)) if self.tamanho else 1.0
        self.df: Counter[str] = Counter()
        for c in self.freq.values():
            self.df.update(c.keys())

    def _idf(self, termo: str) -> float:
        n, df = len(self.freq), self.df.get(termo, 0)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def buscar(
        self, pergunta: str, *, tipo: str | None = None, regiao: str | None = None, limite: int = 8
    ) -> list[Achado]:
        consulta = set(termos(pergunta))
        if not consulta:
            return []
        pontuados: list[tuple[float, str]] = []
        for i, freq in self.freq.items():
            nota = self.grafo.nos[i]
            if (tipo and nota.tipo != tipo) or (regiao and not nota.regiao.startswith(regiao)):
                continue
            pontos = 0.0
            for t in consulta:
                f = freq.get(t, 0)
                if f:
                    pontos += self._idf(t) * f * (K1 + 1) / (f + K1 * (1 - B + B * self.tamanho[i] / self.media))
            if pontos > 0:
                pontuados.append((pontos * (1 + 0.1 * math.log1p(self.grafo.grau(i))), i))
        pontuados.sort(key=lambda p: (-p[0], p[1]))
        return [self._achado(i, p, consulta) for p, i in pontuados[:limite]]

    def _achado(self, i: str, pontos: float, consulta: set[str]) -> Achado:
        n = self.grafo.nos[i]
        return Achado(i, n.titulo, n.tipo, n.regiao, n.descricao, round(pontos, 3), _trecho(n.corpo, consulta))


def _trecho(corpo: str, consulta: set[str]) -> str:
    melhor, pontos = "", 0
    for linha in corpo.splitlines():
        p = len(consulta & set(termos(linha)))
        if p > pontos:
            melhor, pontos = linha.strip(), p
    return melhor[:240]


@dataclass(frozen=True, slots=True)
class Vizinho:
    id: str
    distancia: int
    via: Aresta


def vizinhos(grafo: Grafo, id: str, *, relacao: str | None = None, profundidade: int = 1) -> list[Vizinho]:
    """Nós a até `profundidade` saltos de `id`, em qualquer direção, opcionalmente só por um tipo de relação."""
    profundidade = max(1, min(profundidade, 3))
    vistos = {id}
    fila: deque[tuple[str, int]] = deque([(id, 0)])
    saida: list[Vizinho] = []
    while fila:
        atual, dist = fila.popleft()
        if dist == profundidade:
            continue
        arestas = [*grafo.saida.get(atual, ()), *grafo.entrada.get(atual, ())]
        for a in arestas:
            if relacao and a.tipo != relacao:
                continue
            outro = a.destino if a.origem == atual else a.origem
            if outro not in vistos:
                vistos.add(outro)
                saida.append(Vizinho(outro, dist + 1, a))
                fila.append((outro, dist + 1))
    return saida


def caminho(grafo: Grafo, de: str, ate: str) -> list[Aresta] | None:
    """O caminho mais curto entre dois nós (as arestas, na direção em que foram escritas); None se não há."""
    if de not in grafo.nos or ate not in grafo.nos:
        return None
    anterior: dict[str, tuple[str, Aresta] | None] = {de: None}
    fila: deque[str] = deque([de])
    while fila:
        atual = fila.popleft()
        if atual == ate:
            break
        for a in [*grafo.saida.get(atual, ()), *grafo.entrada.get(atual, ())]:
            outro = a.destino if a.origem == atual else a.origem
            if outro not in anterior:
                anterior[outro] = (atual, a)
                fila.append(outro)
    if ate not in anterior:
        return None
    passos: list[Aresta] = []
    no = ate
    while (passo := anterior[no]) is not None:
        no, aresta = passo
        passos.append(aresta)
    return list(reversed(passos))


def tokens(texto: str) -> int:
    return math.ceil(len(texto) / CARACTERES_POR_TOKEN)


def descrever(grafo: Grafo, id: str, *, corpo: bool = True, limite_corpo: int = 1200) -> str:
    n = grafo.nos[id]
    cabeca = f"## {n.titulo}\n`{id}` · {n.tipo} · {n.confianca}" + (" · só leitura" if n.somente_leitura else "")
    partes = [cabeca]
    if n.descricao:
        partes.append(n.descricao)
    sai = [f"- {a.tipo} → `{a.destino}`" for a in grafo.saida.get(id, ()) if a.tipo != "menciona"]
    entra = [f"- `{a.origem}` {a.tipo} →" for a in grafo.entrada.get(id, ()) if a.tipo != "menciona"]
    if sai or entra:
        partes.append("Relações:\n" + "\n".join([*sai, *entra]))
    if n.fontes:
        partes.append("Fontes: " + ", ".join(n.fontes))
    if corpo and n.corpo.strip():
        texto = n.corpo.strip()
        partes.append(texto if len(texto) <= limite_corpo else texto[:limite_corpo] + " […]")
    return "\n\n".join(partes)


def contexto(indice: Indice, tema: str, *, limite_tokens: int = 3000) -> str:
    """Pacote para "antes de começar": os nós da busca e os vizinhos diretos dos 3 primeiros, até o limite."""
    achados = indice.buscar(tema, limite=6)
    if not achados:
        return f"Nada no cérebro sobre: {tema}"
    ordem = [a.id for a in achados]
    for a in achados[:3]:
        for v in vizinhos(indice.grafo, a.id):
            if v.id not in ordem:
                ordem.append(v.id)
    blocos: list[str] = []
    usados = 0
    restantes: list[str] = []
    for i in ordem:
        bloco = descrever(indice.grafo, i, corpo=i in ordem[:3])
        if usados + tokens(bloco) > limite_tokens:
            restantes.append(i)
            continue
        blocos.append(bloco)
        usados += tokens(bloco)
    if restantes:
        blocos.append("Também relacionados (use cerebro_ler): " + ", ".join(f"`{i}`" for i in restantes))
    return f"# Cérebro: {tema}\n\n" + "\n\n---\n\n".join(blocos)
