from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class Provedor(StrEnum):
    CLAUDE = "claude"
    CURSOR = "cursor"
    OPENCODE = "opencode"


class StatusTarefa(StrEnum):
    TODO = "todo"
    DOING = "doing"
    BLOCK = "block"
    DONE = "done"


class StatusSpec(StrEnum):
    RASCUNHO = "rascunho"
    EM_ANDAMENTO = "em_andamento"
    TRAVADA = "travada"
    CONCLUIDA = "concluida"
    EM_QA = "em_qa"
    PR_ABERTO = "pr_aberto"
    EM_REVISAO = "em_revisao"
    MUDANCAS_PEDIDAS = "mudancas_pedidas"
    APROVADA = "aprovada"
    AGUARDANDO_DONO = "aguardando_dono"
    AGUARDANDO_POLITICA = "aguardando_politica"
    MERGEADA = "mergeada"
    ARQUIVADA = "arquivada"


class TipoMensagem(StrEnum):
    DELEGACAO = "delegacao"
    MENSAGEM = "mensagem"
    CONCLUSAO = "conclusao"
    SISTEMA = "sistema"


@dataclass(frozen=True, slots=True)
class Persona:
    uuid: str
    nome: str
    funcao: str
    provedor: Provedor
    modelo: str
    agente_base: str
    superior: str | None = None
    skills: tuple[str, ...] = ()
    mcps: tuple[str, ...] = ()
    janela_contexto_max: int = 120_000
    pode_criar_personas: bool = False
    max_subordinados: int = 5
    criado_por: str | None = None
    ativo: bool = True
    quem_sou: str = ""
    personalidade: str = ""
    """Tom, valores, estilo de trabalho e colaboração. Vai no prompt; o chefe pode ajustar."""

    @property
    def slug(self) -> str:
        return f"{self.uuid}-{slugify(self.nome)}"


def nome_do_worktree(p: Persona) -> str:
    """Nome da pasta de worktrees e das branches da persona: primeiro nome + prefixo do UUID (único e legível)."""
    return f"{slugify(p.nome).split('-')[0]}-{p.uuid[:8]}"


@dataclass(frozen=True, slots=True)
class CatalogoAgentes:
    provedor: Provedor
    caminho: str


@dataclass(frozen=True, slots=True)
class Gate:
    """Verificação determinística rodada pelo orquestrador (ex.: a suíte de testes do alvo)."""

    comando: str
    timeout_s: int = 600
    integracao: bool = True
    merge: bool = True
    ambiente: tuple[str, ...] = ()
    """Variáveis de ambiente a mais que o gate recebe (o resto do ambiente da fábrica, com tokens, fica de fora)."""


NEGAR_PADRAO = ("dark-factory", "sudo", "git push", "git rebase", "git worktree")


@dataclass(frozen=True, slots=True)
class Sandbox:
    """Comandos de shell negados às personas e caminhos extras que elas não leem (além dos de sempre)."""

    negar: tuple[str, ...] = NEGAR_PADRAO
    leitura_negada: tuple[str, ...] = ()


TIPOS_DE_DESTINO = ("slack", "discord", "teams", "ntfy", "webhook")
MODOS_DE_APROVACAO = ("automatica", "dono", "host")


@dataclass(frozen=True, slots=True)
class Destino:
    """Para onde vão as notificações. A URL fica numa variável de ambiente (`url_env`), nunca no arquivo.
    `eventos` vazio recebe todos."""

    tipo: str
    url_env: str
    eventos: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Fabrica:
    raiz: Path
    nome: str
    repo_alvo: str
    branch_base: str = "main"
    host: str = "auto"
    supervisor: str | None = None
    revisor_pr: str | None = None
    aprovacao: str = "automatica"
    """automatica: a fábrica mergeia o que o revisor aprova. dono: espera o dono aprovar (card, CLI ou MCP).
    host: o PR fica aberto e o merge é do dono no GitHub ou no Azure DevOps; a fábrica detecta e segue."""
    qa: str | None = None
    """Persona de QA: aprova ou reprova a spec antes do PR. Sem ela, só o `comando_qa` (se houver) roda."""
    comando_qa: str | None = None
    """Smoke do alvo rodado na integração antes do PR (ex.: `uv run python -m app --smoke`)."""
    catalogos_agentes: tuple[CatalogoAgentes, ...] = ()
    kbs_externas: tuple[str, ...] = ()
    compactacao_pct: int = 80
    paralelismo_max: int = 6
    teto_gasto_usd: float | None = None
    teto_por_spec_usd: float | None = None
    precos_usd_por_mtok: dict[str, dict[str, float]] = field(default_factory=dict)
    mcps_disponiveis: dict[str, dict[str, Any]] = field(default_factory=dict)
    skills_disponiveis: tuple[str, ...] = ()
    gates: Gate | None = None
    sandbox: Sandbox = Sandbox()
    notificacoes: tuple[Destino, ...] = ()
    isolamento: str = "regras"
    """nenhum | regras | sandbox (ver docs/ISOLATION.md)."""
    timeout_turno_s: int = 1800
    retries_provedor: tuple[float, ...] = (10, 60, 300)
    limite_memoria_linhas: int = 200
    ociosidade_max_h: float | None = 4
    descricao: str = ""


@dataclass(frozen=True, slots=True)
class PullRequest:
    url: str | None = None
    status: str | None = None


@dataclass(frozen=True, slots=True)
class Spec:
    id: str
    titulo: str
    status: StatusSpec
    supervisor: str | None
    dono: str | None
    criada_em: datetime
    pasta: str
    pr: PullRequest = PullRequest()
    custo_usd: float = 0.0
    tokens: int = 0
    corpo: str = ""
    teto_extra_usd: float = 0.0
    """Soma das liberações do dono acima do `teto_por_spec_usd` da fábrica."""
    bloqueada_orcamento: bool = False
    """Atingiu o teto: nenhuma persona é acordada por mensagem desta spec até o dono liberar."""
    issue: str | None = None
    """Issue ou work item que o PR da spec fecha (vem da demanda)."""

    @property
    def branch(self) -> str:
        return f"factory/{self.id.lower()}/integracao"


@dataclass(frozen=True, slots=True)
class Tarefa:
    id: str
    spec: str
    titulo: str
    status: StatusTarefa
    responsavel: str | None = None
    revisor: str | None = None
    criada_por: str | None = None
    depende_de: tuple[str, ...] = ()
    aguardando_revisao: bool = False
    bloqueio: str | None = None
    commit: str | None = None
    corpo: str = ""
    sistema: str | None = None  # tarefa criada pela fábrica: "sincronizacao" ou "gate_merge"


@dataclass(frozen=True, slots=True)
class Mensagem:
    id: str
    de: str
    para: str
    tipo: TipoMensagem
    texto: str
    criada_em: datetime
    urgente: bool = False
    spec: str | None = None
    tarefa: str | None = None


@dataclass(frozen=True, slots=True)
class Span:
    span_id: str
    exec_id: str
    persona: str
    tipo: str
    nome: str
    inicio: datetime
    fim: datetime | None = None
    pai: str | None = None
    spec: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cache: int = 0
    custo_usd: float = 0.0
    estimado: bool = False
    erro: str | None = None
    dados: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Demanda:
    arquivo: str
    titulo: str
    texto: str
    origem: str
    criada_em: datetime
    prioridade: str = "normal"
    spec: str | None = None
    issue: str | None = None
    """Número da issue (GitHub) ou do work item (Azure DevOps) de onde a demanda veio."""


def slugify(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "sem-nome"
