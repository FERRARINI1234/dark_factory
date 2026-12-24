from __future__ import annotations

import re
import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from dark_factory.domain.models import Demanda, Fabrica, Persona, Spec, StatusTarefa, Tarefa, slugify
from dark_factory.domain.states import validar_transicao_tarefa
from dark_factory.store import codec
from dark_factory.store.frontmatter_io import acrescentar_secao, gravar_md, ler_md, ler_md_texto

GITIGNORE = "repo/\nworktrees/\n.runtime/\n"
PASTAS = ("agentes", "personas", "specs", "cerebro", "demandas/entrada", "demandas/aceitas")
SECOES_MEMORIA = ("Sobre o projeto", "Preferências do dono", "Aprendizados", "Erros a evitar")
PASTAS_ANTIGAS = {"adr": "cerebro/arquitetura/decisoes", "notes": "cerebro/notas", "knowledgebase": "cerebro/notas"}
"""Fábricas criadas antes do cérebro: o conteúdo destas pastas migra para o cérebro (`migrar_para_cerebro`)."""
MAPA_INICIAL = """# Mapa do projeto

Ainda vazio. A primeira demanda da fábrica monta o cérebro: visão geral, componentes, padrões, regras de negócio.

Regiões: negocio/ · arquitetura/ · padroes/ · operacao/ · codigo/ · historico/ · notas/
"""


class NaoEncontrado(LookupError):
    pass


def agora() -> datetime:
    return datetime.now().astimezone()


class FactoryStore:
    """Único escritor dos arquivos da fábrica. Tudo que vai para o git da fábrica passa por aqui."""

    def __init__(self, raiz: Path) -> None:
        self.raiz = raiz
        self._fabrica_salva = False

    # ---------- estrutura ----------
    @classmethod
    def criar(cls, fabrica: Fabrica) -> FactoryStore:
        raiz = fabrica.raiz
        raiz.mkdir(parents=True, exist_ok=True)
        for pasta in PASTAS:
            (raiz / pasta).mkdir(parents=True, exist_ok=True)
            (raiz / pasta / ".gitkeep").touch()
        (raiz / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        gravar_md(raiz / "cerebro" / "MAPA.md", {"tipo": "mapa", "titulo": f"Mapa de {fabrica.nome}"}, MAPA_INICIAL)
        loja = cls(raiz)
        loja.salvar_fabrica(fabrica)
        if not (raiz / ".git").exists():
            loja._git("init", "-q", "-b", "main")
        loja.commit(f"fabrica: cria {fabrica.nome}")
        return loja

    @property
    def runtime(self) -> Path:
        return self.raiz / ".runtime"

    # ---------- fábrica ----------
    def carregar_fabrica(self) -> Fabrica:
        meta, corpo = ler_md(self.raiz / "FACTORY.md")
        titulo = f"# {meta.get('nome', '')}"
        descricao = corpo.strip().removeprefix(titulo).strip()
        return codec.fabrica_de_meta(self.raiz, meta, descricao)

    def salvar_fabrica(self, fabrica: Fabrica) -> None:
        corpo = f"# {fabrica.nome}\n\n{fabrica.descricao}".rstrip()
        gravar_md(self.raiz / "FACTORY.md", codec.fabrica_para_meta(fabrica), corpo)
        self._fabrica_salva = True

    def carregar_fabrica_commitada(self) -> Fabrica:
        """FACTORY.md como está no último commit: o que vale para gates, que personas não podem trocar pelo shell."""
        r = subprocess.run(["git", "show", "HEAD:FACTORY.md"], cwd=self.raiz, capture_output=True, text=True)
        if r.returncode != 0:
            return self.carregar_fabrica()
        meta, corpo = ler_md_texto(r.stdout)
        return codec.fabrica_de_meta(self.raiz, meta, corpo.strip().removeprefix(f"# {meta.get('nome', '')}").strip())

    def fabrica_alterada_fora(self) -> bool:
        """FACTORY.md mudou em disco sem passar por salvar_fabrica (ex.: editado pelo shell de uma persona)."""
        return bool(self._git_opcional("status", "--porcelain", "--", "FACTORY.md"))

    # ---------- personas ----------
    def _pasta_persona(self, uuid: str) -> Path:
        achadas = sorted((self.raiz / "personas").glob(f"{uuid}-*"))
        if not achadas:
            raise NaoEncontrado(f"persona {uuid}")
        return achadas[0]

    def persona_existe(self, uuid: str) -> bool:
        return any((self.raiz / "personas").glob(f"{uuid}-*"))

    def listar_personas(self) -> list[Persona]:
        personas = []
        for arq in sorted((self.raiz / "personas").glob("*/PERSONA.md")):
            meta, corpo = ler_md(arq)
            personas.append(codec.persona_de_meta(meta, _secao(corpo, "Quem sou")))
        return personas

    def obter_persona(self, uuid: str) -> Persona:
        meta, corpo = ler_md(self._pasta_persona(uuid) / "PERSONA.md")
        return codec.persona_de_meta(meta, _secao(corpo, "Quem sou"), _secao(corpo, "Personalidade"))

    def salvar_persona(self, persona: Persona) -> Path:
        try:
            pasta = self._pasta_persona(persona.uuid)
        except NaoEncontrado:
            pasta = self.raiz / "personas" / persona.slug
        corpo = f"## Quem sou\n{persona.quem_sou.strip()}\n\n## Função\n{persona.funcao}\n"
        if persona.personalidade.strip():
            corpo += f"\n## Personalidade\n{persona.personalidade.strip()}\n"
        gravar_md(pasta / "PERSONA.md", codec.persona_para_meta(persona), corpo)
        if not (pasta / "MEMORIA.md").exists():
            gravar_md(pasta / "MEMORIA.md", {"persona": persona.uuid}, "".join(f"## {s}\n\n" for s in SECOES_MEMORIA))
        if not (pasta / "TAREFAS.md").exists():
            gravar_md(pasta / "TAREFAS.md", {"persona": persona.uuid}, "## Tarefas realizadas\n")
        return pasta

    def ler_memoria(self, uuid: str) -> str:
        return ler_md(self._pasta_persona(uuid) / "MEMORIA.md")[1]

    def acrescentar_memoria(self, uuid: str, texto: str, secao: str = "Aprendizados") -> None:
        """Acrescenta uma linha datada no fim da seção (criada se faltar, como em memórias antigas)."""
        if secao not in SECOES_MEMORIA:
            raise ValueError(f"seção de memória '{secao}' não existe: {', '.join(SECOES_MEMORIA)}")
        caminho = self._pasta_persona(uuid) / "MEMORIA.md"
        meta, corpo = ler_md(caminho)
        linha = f"- ({agora():%Y-%m-%d}) {texto.strip()}"
        gravar_md(caminho, meta, _inserir_na_secao(corpo, secao, linha))

    def reescrever_memoria(self, uuid: str, texto: str) -> int:
        """Troca a memória pela versão consolidada, mantendo as quatro seções. Devolve o número de linhas."""
        caminho = self._pasta_persona(uuid) / "MEMORIA.md"
        meta, _ = ler_md(caminho)
        corpo = texto.strip() + "\n"
        for secao in SECOES_MEMORIA:
            if not re.search(rf"^## {re.escape(secao)}\s*$", corpo, re.M):
                corpo += f"\n## {secao}\n"
        gravar_md(caminho, meta, corpo)
        return len(corpo.splitlines())

    def acrescentar_historico(self, uuid: str, linha: str) -> None:
        acrescentar_secao(self._pasta_persona(uuid) / "TAREFAS.md", f"- {linha.strip()}")

    # ---------- specs ----------
    def listar_specs(self) -> list[Spec]:
        specs = []
        for arq in sorted((self.raiz / "specs").glob("*/SPEC.md")):
            meta, corpo = ler_md(arq)
            specs.append(codec.spec_de_meta(meta, arq.parent.name, corpo))
        return specs

    def obter_spec(self, spec_id: str) -> Spec:
        for spec in self.listar_specs():
            if spec.id.lower() == spec_id.lower():
                return spec
        raise NaoEncontrado(f"spec {spec_id}")

    def proximo_id_spec(self) -> str:
        numeros = [int(m.group(1)) for s in self.listar_specs() if (m := re.search(r"(\d+)$", s.id))]
        return f"SPEC-{max(numeros, default=0) + 1:03d}"

    def salvar_spec(self, spec: Spec) -> None:
        gravar_md(self.raiz / "specs" / spec.pasta / "SPEC.md", codec.spec_para_meta(spec), spec.corpo)
        for status in StatusTarefa:
            (self.raiz / "specs" / spec.pasta / "tarefas" / status.value).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def pasta_para_spec(spec_id: str, titulo: str) -> str:
        return f"{spec_id.lower()}-{slugify(titulo)[:40]}".rstrip("-")

    # ---------- tarefas ----------
    def _pasta_tarefas(self, spec_id: str) -> Path:
        return self.raiz / "specs" / self.obter_spec(spec_id).pasta / "tarefas"

    def listar_tarefas(self, spec_id: str) -> list[Tarefa]:
        base = self._pasta_tarefas(spec_id)
        tarefas = []
        for status in StatusTarefa:
            for arq in sorted((base / status.value).glob("T-*.md")):
                meta, corpo = ler_md(arq)
                tarefas.append(codec.tarefa_de_meta(meta, status, corpo))
        return sorted(tarefas, key=lambda t: t.id)

    def obter_tarefa(self, spec_id: str, tarefa_id: str) -> Tarefa:
        for tarefa in self.listar_tarefas(spec_id):
            if tarefa.id == tarefa_id:
                return tarefa
        raise NaoEncontrado(f"{spec_id}/{tarefa_id}")

    def proximo_id_tarefa(self, spec_id: str) -> str:
        numeros = [int(t.id.split("-")[1]) for t in self.listar_tarefas(spec_id)]
        return f"T-{max(numeros, default=0) + 1:02d}"

    def salvar_tarefa(self, tarefa: Tarefa) -> None:
        """Grava a tarefa na pasta do seu status. Mudança de status = mover o arquivo, validada."""
        base = self._pasta_tarefas(tarefa.spec)
        anterior = next(base.glob(f"*/{tarefa.id}-*.md"), None)
        if anterior is not None:
            meta_ant, corpo_ant = ler_md(anterior)
            atual = codec.tarefa_de_meta(meta_ant, StatusTarefa(anterior.parent.name), corpo_ant)
            if atual.status is not tarefa.status:
                validar_transicao_tarefa(replace(atual, commit=tarefa.commit, bloqueio=tarefa.bloqueio), tarefa.status)
            anterior.unlink()
        destino = base / tarefa.status.value / f"{tarefa.id}-{slugify(tarefa.titulo)[:40]}.md"
        gravar_md(destino, codec.tarefa_para_meta(tarefa), tarefa.corpo)

    # ---------- conhecimento (atalhos para o cérebro) ----------
    def escrever_nota(self, titulo: str, texto: str, spec: str | None = None) -> Path:
        prefixo = f"{agora():%Y-%m-%d}-{spec.lower()}-" if spec else f"{agora():%Y-%m-%d}-"
        caminho = self.raiz / "cerebro" / "notas" / f"{prefixo}{slugify(titulo)[:50]}.md"
        meta = {"tipo": "nota", "titulo": titulo, "spec": spec, "atualizado_em": f"{agora():%Y-%m-%d}"}
        gravar_md(caminho, meta, texto)
        return caminho

    def escrever_adr(self, titulo: str, contexto: str, decisao: str, consequencias: str) -> Path:
        pasta = self.raiz / "cerebro" / "arquitetura" / "decisoes"
        numeros = [int(m.group(1)) for a in pasta.glob("ADR-*.md") if (m := re.match(r"ADR-(\d+)", a.name))]
        numero = max(numeros, default=0) + 1
        caminho = pasta / f"ADR-{numero:04d}-{slugify(titulo)[:50]}.md"
        corpo = f"# {titulo}\n\n## Contexto\n{contexto}\n\n## Decisão\n{decisao}\n\n## Consequências\n{consequencias}\n"
        meta = {
            "tipo": "decisao",
            "titulo": titulo,
            "numero": numero,
            "status": "aceita",
            "data": f"{agora():%Y-%m-%d}",
        }
        gravar_md(caminho, meta, corpo)
        return caminho

    def promover_conhecimento(self, titulo: str, texto: str, autor: str) -> Path:
        caminho = self.raiz / "cerebro" / "notas" / f"{slugify(titulo)[:60]}.md"
        if caminho.exists():
            acrescentar_secao(caminho, f"\n- ({agora():%Y-%m-%d}, {autor}) {texto.strip()}")
        else:
            meta = {"tipo": "nota", "titulo": titulo, "autor": autor, "atualizado_em": f"{agora():%Y-%m-%d}"}
            gravar_md(caminho, meta, f"# {titulo}\n\n- {texto.strip()}\n")
        return caminho

    def ler_mapa(self) -> str:
        """Corpo do cerebro/MAPA.md (sem o frontmatter), ou vazio."""
        caminho = self.raiz / "cerebro" / "MAPA.md"
        return ler_md(caminho)[1] if caminho.exists() else ""

    def migrar_para_cerebro(self) -> list[str]:
        """Fábrica de antes do cérebro: move adr/, notes/ e knowledgebase/ para dentro de cerebro/ (com o tipo
        no frontmatter) e cria o MAPA.md. Idempotente. Devolve o que foi movido (vazio se nada)."""
        movidos: list[str] = []
        for antiga, nova in PASTAS_ANTIGAS.items():
            origem = self.raiz / antiga
            if not origem.is_dir():
                continue
            for arq in sorted(origem.glob("*.md")):
                meta, corpo = ler_md(arq)
                meta.setdefault("tipo", "decisao" if antiga == "adr" else "nota")
                destino = self.raiz / nova / arq.name
                if destino.exists():
                    destino = destino.with_name(f"{arq.stem}-{antiga}.md")
                gravar_md(destino, meta, corpo)
                arq.unlink()
                movidos.append(f"{antiga}/{arq.name} → {destino.relative_to(self.raiz)}")
            for resto in origem.iterdir():
                if resto.name == ".gitkeep":
                    resto.unlink()
            if not any(origem.iterdir()):
                origem.rmdir()
        mapa = self.raiz / "cerebro" / "MAPA.md"
        if not mapa.exists():
            nome = self.carregar_fabrica().nome
            gravar_md(mapa, {"tipo": "mapa", "titulo": f"Mapa de {nome}"}, MAPA_INICIAL)
            movidos.append("cerebro/MAPA.md criado")
        return movidos

    # ---------- demandas ----------
    def registrar_demanda(self, demanda: Demanda) -> Demanda:
        nome = f"{demanda.criada_em:%Y-%m-%d-%H%M%S}-{slugify(demanda.titulo)[:50]}.md"
        caminho = self.raiz / "demandas" / "entrada" / nome
        gravar_md(caminho, codec.demanda_para_meta(demanda), demanda.texto)
        return replace(demanda, arquivo=str(caminho.relative_to(self.raiz)))

    def demandas_pendentes(self) -> list[Demanda]:
        pendentes = []
        for arq in sorted((self.raiz / "demandas" / "entrada").glob("*.md")):
            meta, corpo = ler_md(arq)
            pendentes.append(codec.demanda_de_meta(str(arq.relative_to(self.raiz)), meta, corpo))
        return pendentes

    def aceitar_demanda(self, demanda: Demanda) -> None:
        origem = self.raiz / demanda.arquivo
        destino = self.raiz / "demandas" / "aceitas" / origem.name
        gravar_md(destino, codec.demanda_para_meta(demanda), demanda.texto)
        origem.unlink(missing_ok=True)

    # ---------- git da fábrica ----------
    def commit(self, mensagem: str) -> bool:
        """Commita o estado. FACTORY.md só entra quando foi gravado por salvar_fabrica."""
        self._git("add", "-A", "--", ".", ":!FACTORY.md")
        if self._fabrica_salva:
            self._git("add", "--", "FACTORY.md")
            self._fabrica_salva = False
        if not self._git("diff", "--cached", "--name-only").strip():
            return False
        identidade: list[str] = []
        if not self._git_opcional("config", "user.name"):
            identidade = ["-c", "user.name=dark_factory", "-c", "user.email=dark_factory@localhost"]
        self._git(*identidade, "commit", "-q", "-m", mensagem)
        return True

    def _git_opcional(self, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=self.raiz, capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.raiz, check=True, capture_output=True, text=True).stdout


def _inserir_na_secao(corpo: str, secao: str, linha: str) -> str:
    m = re.search(rf"^## {re.escape(secao)}[ \t]*(?:\n|\Z)(.*?)(?=^## |\Z)", corpo, re.S | re.M)
    if not m:
        return corpo.rstrip() + f"\n\n## {secao}\n{linha}\n"
    conteudo = m.group(1).rstrip()
    novo = (conteudo + "\n" if conteudo else "") + linha + "\n\n"
    cabecalho = corpo[: m.start(1)]
    return cabecalho + ("" if cabecalho.endswith("\n") else "\n") + novo + corpo[m.end(1) :].lstrip("\n")


def _secao(corpo: str, titulo: str) -> str:
    m = re.search(rf"^## {re.escape(titulo)}\n(.*?)(?=^## |\Z)", corpo, re.S | re.M)
    return m.group(1).strip() if m else ""
