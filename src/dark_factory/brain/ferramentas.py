"""Regras das ferramentas MCP do cérebro. Cada método recebe quem chama e devolve texto para o LLM."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from dark_factory.brain import graphify
from dark_factory.brain.consulta import Indice, caminho, contexto, descrever, vizinhos
from dark_factory.brain.escrita import EscritaInvalida, EscritorCerebro
from dark_factory.brain.grafo import Cerebro, Grafo
from dark_factory.brain.lint import Relatorio, verificar
from dark_factory.orchestrator.events import EventBus
from dark_factory.store.factory_store import FactoryStore


class RecusaCerebro(ToolError):
    """Motivo devolvido ao LLM quando a operação no cérebro não pode ser feita."""


def _relacoes(texto: Sequence[str] | str) -> list[tuple[str, str]]:
    """Aceita ["implementada_em codigo/x", ...] ou uma string com uma relação por linha."""
    linhas = texto.splitlines() if isinstance(texto, str) else list(texto)
    pares = []
    for linha in linhas:
        partes = linha.strip().lstrip("-* ").replace("[[", "").replace("]]", "").split(maxsplit=1)
        if len(partes) == 2:
            pares.append((partes[0], partes[1].strip()))
        elif partes:
            raise RecusaCerebro(f"Relação '{linha}' deve ser '<tipo> <nó>', por exemplo 'aplica_se_a negocio/x'.")
    return pares


class FerramentasCerebro:
    def __init__(self, store: FactoryStore, eventos: EventBus | None = None) -> None:
        self.store = store
        self.eventos = eventos
        fabrica = store.carregar_fabrica()
        self.cerebro = Cerebro(store.raiz, fabrica.kbs_externas, fabrica.branch_base)
        self.escritor = EscritorCerebro(store.raiz)
        self._indice: Indice | None = None

    def _publicar(self, tipo: str, **dados: object) -> None:
        if self.eventos:
            self.eventos.publicar(tipo, **dados)

    def grafo(self) -> Grafo:
        return self.cerebro.recarregar()

    def indice(self) -> Indice:
        grafo = self.grafo()
        if self._indice is None or self._indice.grafo is not grafo:
            self._indice = Indice(grafo)
        return self._indice

    def _no(self, ref: str) -> str:
        grafo = self.grafo()
        id = grafo.resolver(ref)
        if id is None:
            sugestoes = [a.id for a in self.indice().buscar(ref, limite=3)]
            dica = f" Talvez: {', '.join(sugestoes)}." if sugestoes else ""
            raise RecusaCerebro(f"'{ref}' não existe no cérebro.{dica}")
        return id

    # ---------- leitura ----------
    def buscar(self, pergunta: str, tipo: str | None = None, regiao: str | None = None) -> str:
        achados = self.indice().buscar(pergunta, tipo=tipo, regiao=regiao)
        if not achados:
            return f"Nada no cérebro sobre: {pergunta}"
        linhas = [
            f"- `{a.id}` ({a.tipo}) {a.titulo}: {a.descricao}" + (f"\n  > {a.trecho}" if a.trecho else "")
            for a in achados
        ]
        return "\n".join(linhas)

    def ler(self, no: str) -> str:
        id = self._no(no)
        return descrever(self.grafo(), id, limite_corpo=20_000)

    def ver_vizinhos(self, no: str, relacao: str | None = None, profundidade: int = 1) -> str:
        id = self._no(no)
        grafo = self.grafo()
        achados = vizinhos(grafo, id, relacao=relacao, profundidade=profundidade)
        if not achados:
            return f"`{id}` não tem vizinhos" + (f" por '{relacao}'." if relacao else ".")
        linhas = []
        for v in achados:
            n = grafo.nos[v.id]
            seta = f"{v.via.origem} {v.via.tipo} → {v.via.destino}"
            linhas.append(f"- [{v.distancia}] `{v.id}` ({n.tipo}) {n.titulo} · via {seta}")
        return "\n".join(linhas)

    def ver_caminho(self, de: str, ate: str) -> str:
        origem, destino = self._no(de), self._no(ate)
        passos = caminho(self.grafo(), origem, destino)
        if passos is None:
            return f"Não há caminho entre `{origem}` e `{destino}`."
        if not passos:
            return "São o mesmo nó."
        return "\n".join(f"{i}. `{a.origem}` {a.tipo} → `{a.destino}`" for i, a in enumerate(passos, 1))

    def montar_contexto(self, tema: str) -> str:
        return contexto(self.indice(), tema)

    def relatorio(self) -> Relatorio:
        fabrica = self.store.carregar_fabrica()
        return verificar(self.grafo(), self.store.raiz / "repo", fabrica.branch_base)

    def lacunas(self) -> str:
        return self.relatorio().texto()

    # ---------- escrita ----------
    def registrar(
        self,
        autor: str,
        tipo: str,
        titulo: str,
        descricao: str,
        corpo: str = "",
        relacoes: Sequence[str] | str = (),
        fontes: Sequence[str] = (),
        tags: Sequence[str] = (),
        confianca: str = "verificada",
        no: str | None = None,
    ) -> str:
        try:
            id, criada = self.escritor.registrar(
                self.grafo(),
                autor=autor,
                tipo=tipo,
                titulo=titulo,
                descricao=descricao,
                corpo=corpo,
                relacoes=_relacoes(relacoes),
                fontes=fontes,
                tags=tags,
                confianca=confianca,
                id=no,
            )
        except EscritaInvalida as exc:
            raise RecusaCerebro(str(exc)) from exc
        self.store.commit(f"cerebro: {'cria' if criada else 'atualiza'} {id} ({autor})")
        self._publicar("cerebro", acao="registrar", no=id, por=autor)
        return f"{'Criada' if criada else 'Atualizada'}: `{id}`."

    def ligar(self, autor: str, de: str, relacao: str, ate: str) -> str:
        try:
            feito = self.escritor.ligar(self.grafo(), de, relacao, ate)
        except EscritaInvalida as exc:
            raise RecusaCerebro(str(exc)) from exc
        self.store.commit(f"cerebro: liga {feito} ({autor})")
        self._publicar("cerebro", acao="ligar", por=autor)
        return f"Ligado: {feito}."

    def mapear_codigo(self, autor: str) -> str:
        """Região codigo/ a partir do Graphify (opcional). Sem ele, diz como fazer pelo caminho nativo."""
        try:
            resultado = graphify.mapear_codigo(self.store.raiz, self.store.carregar_fabrica().branch_base)
        except graphify.GraphifyIndisponivel as exc:
            raise RecusaCerebro(str(exc)) from exc
        self.store.commit(f"cerebro: mapa de código pelo Graphify ({autor})")
        self._publicar("cerebro", acao="mapear_codigo", por=autor)
        return resultado.texto() + " Enriqueça as descrições e ligue regras aos módulos com implementada_em."

    def promover(self, autor: str, no: str, kb: str) -> str:
        pasta = Path(kb).expanduser()
        if pasta.resolve() not in {k.resolve() for k in self.cerebro.kbs}:
            raise RecusaCerebro(f"{kb} não está em kbs_externas da fábrica; acrescente-a antes de promover.")
        try:
            novo = self.escritor.promover(self.grafo(), no, pasta)
        except EscritaInvalida as exc:
            raise RecusaCerebro(str(exc)) from exc
        self.store.commit(f"cerebro: promove {no} para {novo} ({autor})")
        return f"Promovida: agora é `{novo}`, e os links do cérebro apontam para ela."
