"""Migrates a factory from the 0.6 format (Portuguese names) to the 0.7 format (English names).

This is the only module that knows the old names. `open_factory` runs it when it finds the old format, and
`dark-factory migrate` runs it by hand. Every step skips what is already in the new format, so an interrupted
migration can run again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from dark_factory.store.factory_store import INITIAL_MAP, FactoryStore
from dark_factory.store.frontmatter_io import read_md, write_md

log = logging.getLogger(__name__)

COMMIT_MESSAGE = "migrate to 0.7 format"

FOLDERS = (
    ("personas", "agents"),
    ("agentes", "roles"),
    ("demandas", "requests"),
    ("cerebro", "knowledge"),
    ("requests/entrada", "requests/inbox"),
    ("requests/aceitas", "requests/accepted"),
    ("knowledge/negocio", "knowledge/business"),
    ("knowledge/business/entidades", "knowledge/business/entities"),
    ("knowledge/business/regras", "knowledge/business/rules"),
    ("knowledge/business/indicadores", "knowledge/business/metrics"),
    ("knowledge/arquitetura", "knowledge/architecture"),
    ("knowledge/architecture/componentes", "knowledge/architecture/components"),
    ("knowledge/architecture/integracoes", "knowledge/architecture/integrations"),
    ("knowledge/architecture/decisoes", "knowledge/architecture/decisions"),
    ("knowledge/padroes", "knowledge/patterns"),
    ("knowledge/operacao", "knowledge/operations"),
    ("knowledge/codigo", "knowledge/code"),
    ("knowledge/historico", "knowledge/history"),
    ("knowledge/notas", "knowledge/notes"),
    ("knowledge/personas", "knowledge/agents"),
    (".runtime/sessoes", ".runtime/sessions"),
    (".runtime/caixas", ".runtime/inboxes"),
    (".runtime/linhas", ".runtime/timeline"),
    (".runtime/gates", ".runtime/checks"),
    (".runtime/orcamento", ".runtime/budget"),
    (".runtime/ociosidade.json", ".runtime/idle.json"),
)
"""Moves in order; a later pair can use a name an earlier one created."""

FILES = {
    "PERSONA.md": "AGENT.md",
    "MEMORIA.md": "MEMORY.md",
    "TAREFAS.md": "TASKS.md",
    "MAPA.md": "MAP.md",
    "contexto.md": "context.md",
    "conversa.jsonl": "conversation.jsonl",
    "estado.json": "state.json",
}
FILE_FOLDERS = ("agents", "knowledge", ".runtime/sessions")

LEGACY_FOLDERS = {
    "adr": "knowledge/architecture/decisions",
    "notes": "knowledge/notes",
    "knowledgebase": "knowledge/notes",
}
"""Folders of factories from before the knowledge base (0.3 and earlier)."""

PATH_SEGMENTS = {
    "negocio": "business",
    "entidades": "entities",
    "regras": "rules",
    "indicadores": "metrics",
    "arquitetura": "architecture",
    "componentes": "components",
    "integracoes": "integrations",
    "decisoes": "decisions",
    "padroes": "patterns",
    "operacao": "operations",
    "codigo": "code",
    "historico": "history",
    "notas": "notes",
    "personas": "agents",
}
"""Folder names inside knowledge links (`[[negocio/regras/frete]]`)."""

KEYS = {
    "acao": "action",
    "adicionadas": "added",
    "agente": "role",
    "agente_base": "role",
    "aguardando_revisao": "awaiting_review",
    "alertada_em": "alerted_at",
    "alvo": "target",
    "ambiente": "env",
    "aprovacao": "approval",
    "aprovado": "approved",
    "arestas": "edges",
    "arquivo": "file",
    "arquivos": "files",
    "ate": "until",
    "atingido": "reached",
    "ativo": "active",
    "atraso_s": "delay_s",
    "atualizado_em": "updated_at",
    "autor": "author",
    "avisado": "notified",
    "aviso": "notice",
    "bloqueada_orcamento": "budget_blocked",
    "bloqueio": "blocker",
    "branch_base": "base_branch",
    "caminho": "path",
    "catalogos_agentes": "role_catalogs",
    "chefe": "manager",
    "codigo": "code",
    "comando": "command",
    "comando_qa": "qa_command",
    "comentarios": "comments",
    "compactacao_pct": "compaction_pct",
    "confianca": "confidence",
    "conflitos": "conflicts",
    "conteudo": "content",
    "contexto": "context",
    "corpo": "body",
    "criada_em": "created_at",
    "criada_por": "created_by",
    "criado_por": "created_by",
    "custo": "cost",
    "custo_usd": "cost_usd",
    "dados": "data",
    "de": "sender",
    "decisao": "decision",
    "depende_de": "depends_on",
    "descricao": "description",
    "desde": "since",
    "destino": "destination",
    "dono": "owner",
    "duracao_s": "duration_s",
    "em": "at",
    "em_turno": "in_turn",
    "entregue_em": "delivered_at",
    "erro": "error",
    "erros": "errors",
    "estado": "state",
    "estimado": "estimated",
    "evento": "event",
    "eventos": "events",
    "fabrica": "factory",
    "fase": "phase",
    "fim": "end",
    "fontes": "sources",
    "funcao": "title",
    "gate": "checks",
    "gates": "checks",
    "gerado_por": "generated_by",
    "horas": "hours",
    "inicio": "start",
    "integracao": "integration",
    "isolamento": "isolation",
    "janela_contexto_max": "context_window_max",
    "kbs_externas": "external_knowledge",
    "leitura_negada": "deny_read",
    "limite_memoria_linhas": "memory_max_lines",
    "mais_usd": "more_usd",
    "max_subordinados": "max_reports",
    "mcps_disponiveis": "available_mcps",
    "memoria": "memory",
    "mensagem": "message",
    "mensagens": "messages",
    "modelo": "model",
    "motivo": "reason",
    "motivos": "reasons",
    "negar": "deny",
    "no": "node",
    "nome": "name",
    "nota": "note",
    "notificacoes": "notifications",
    "numero": "number",
    "ociosidade": "idleness",
    "ociosidade_max_h": "idle_max_hours",
    "orcamento": "budget",
    "origem": "source",
    "pai": "parent",
    "papel": "role",
    "para": "recipient",
    "paralelismo_max": "max_parallel",
    "pasta": "folder",
    "persona": "agent",
    "persona_uuid": "agent_uuid",
    "personalidade": "personality",
    "pode_criar_personas": "can_hire",
    "por": "by",
    "precos_usd_por_mtok": "prices_usd_per_mtok",
    "prioridade": "priority",
    "provedor": "provider",
    "quem_sou": "about",
    "rastro": "trace",
    "regiao": "region",
    "relacoes": "relations",
    "removidas": "removed",
    "repo_alvo": "target_repo",
    "responsavel": "assignee",
    "resultado": "result",
    "retomada": "resumed",
    "retomar_id": "resume_id",
    "retries_provedor": "provider_retries",
    "revisoes": "reviews",
    "revisor": "reviewer",
    "revisor_pr": "reviewer",
    "rotulo": "label",
    "saida": "output",
    "segundos": "seconds",
    "sessao_id": "session_id",
    "sistema": "system",
    "situacao": "situation",
    "skills_disponiveis": "available_skills",
    "somente_leitura": "read_only",
    "subordinados": "reports",
    "superior": "manager",
    "tarefa": "task",
    "tarefa_atual": "current_task",
    "tentativa": "attempt",
    "tentativas": "attempts",
    "teto_extra_usd": "extra_budget_usd",
    "teto_gasto_usd": "budget_usd",
    "teto_por_spec_usd": "budget_per_spec_usd",
    "teto_usd": "budget_usd",
    "texto": "text",
    "timeout_turno_s": "turn_timeout_s",
    "tipo": "kind",
    "tipo_padrao": "default_kind",
    "titulo": "title",
    "travada": "stuck",
    "ultima_entrada": "last_entry",
    "urgente": "urgent",
    "versao": "version",
}
"""Old key -> new key, in front matter and in .runtime JSON at any depth."""

OPAQUE_KEYS = frozenset({"available_mcps", "env"})
"""Keys whose values belong to the user (MCP servers, environment): left as they are."""

PRICE_KEYS = {"entrada": "input", "saida": "output"}
"""Keys inside each model of `prices_usd_per_mtok` (the model names are the user's and stay)."""

STATUS = {
    "rascunho": "draft",
    "em_andamento": "in_progress",
    "travada": "stuck",
    "concluida": "tasks_done",
    "em_qa": "in_qa",
    "pr_aberto": "pr_open",
    "em_revisao": "in_review",
    "mudancas_pedidas": "changes_requested",
    "aprovada": "approved",
    "aguardando_dono": "awaiting_owner",
    "aguardando_politica": "awaiting_policy",
    "mergeada": "merged",
    "arquivada": "archived",
    "block": "blocked",
    "aberto": "open",
    "mergeado": "merged",
    "fechado": "closed",
    "ociosa": "idle",
    "trabalhando": "working",
    "aguardando_ordens": "awaiting_orders",
    "dispensada": "dismissed",
    "alertada": "alerted",
    "encerrada": "closed",
    "retomando": "resuming",
    "renovada": "renewed",
    "aceita": "accepted",
}

ACTIONS = {
    "criada": "created",
    "iniciada": "started",
    "concluida": "completed",
    "devolvida": "returned",
    "aprovada": "approved",
    "bloqueada": "blocked",
    "desbloqueada": "unblocked",
    "tentativa": "attempt",
    "integrado": "integrated",
    "integrada": "integrated",
    "sincronizado": "synced",
    "sincronizada": "synced",
    "mergeado": "merged",
    "editada": "edited",
    "desativada": "disabled",
    "dispensada": "dismissed",
    "habilidades": "skills",
    "historico": "history",
    "ligar": "link",
    "mapear_codigo": "map_code",
    "personalidade": "personality",
    "registrar": "register",
}

KINDS = {
    "fabrica": "factory",
    "persona": "agent",
    "tarefa": "task",
    "gate": "checks",
    "gate_inicio": "checks_started",
    "gate_abortado": "checks_aborted",
    "revisao": "review",
    "aprovacao": "approval",
    "orcamento": "budget",
    "travamento": "stuck",
    "cerebro": "knowledge",
    "notificacao": "notification",
    "turno": "turn",
    "delegacao": "assignment",
    "mensagem": "message",
    "conclusao": "completion",
    "sistema": "system",
    "mapa": "map",
    "glossario": "glossary",
    "entidade": "entity",
    "regra": "rule",
    "indicador": "metric",
    "componente": "component",
    "integracao": "integration",
    "decisao": "decision",
    "padrao": "pattern",
    "modulo": "module",
    "nota": "note",
    "ferramenta": "tool",
    "erro": "error",
    "texto": "text",
}

SKILLS = {"cerebro-curar": "knowledge-curate", "cerebro-mapear-codigo": "knowledge-map-code"}

VALUES: dict[str, dict[str, str]] = {
    "status": STATUS,
    "action": ACTIONS,
    "kind": KINDS,
    "decision": {"aprovar": "approve", "pedir_mudancas": "request_changes", "reprovar": "reject"},
    "role": {
        "entrada": "entry",
        "persona": "agent",
        "ferramenta": "tool",
        "revisor-pr": "reviewer",
        "bibliotecaria": "librarian",
    },
    "skills": SKILLS,
    "available_skills": SKILLS,
    "sender": {"usuario": "owner"},
    "recipient": {"usuario": "owner"},
    "notice": {"ociosidade": "idleness"},
    "source": {"arquivo": "file"},
    "system": {"sincronizacao": "sync", "gate_merge": "merge_checks"},
    "approval": {"automatica": "auto", "dono": "owner"},
    "isolation": {"nenhum": "none", "regras": "rules"},
    "priority": {"urgente": "high", "baixa": "low", "alta": "high"},
    "confidence": {"verificada": "verified", "inferida": "inferred", "a_confirmar": "unconfirmed"},
    "events": {
        "persona_travada": "stuck_agent",
        "gate_falhou_3x": "checks_failed_3x",
        "teto_80": "budget_80",
        "teto_100": "budget_100",
        "teto_spec": "spec_budget",
        "spec_aguardando_dono": "spec_awaiting_owner",
        "pr_aberto": "pr_open",
        "spec_mergeada": "spec_merged",
    },
}
"""New key -> (old value -> new value)."""

HEADINGS = {
    "Demanda": "Request",
    "Objetivo": "Goal",
    "Definição de pronto": "Definition of done",
    "Critério de pronto": "Definition of done",
    "Descrição": "Description",
    "Histórico": "History",
    "Como foi": "How it went",
    "Quem sou": "About",
    "Função": "Title",
    "Personalidade": "Personality",
    "Relações": "Relations",
    "Tarefas realizadas": "Completed tasks",
    "Sobre o projeto": "About the project",
    "Preferências do dono": "Owner preferences",
    "Aprendizados": "Learnings",
    "Erros a evitar": "Mistakes to avoid",
    "Contexto": "Context",
    "Decisão": "Decision",
    "Consequências": "Consequences",
    "Define": "Defines",
    "Arquivos mudados": "Changed files",
    "Nós tocados": "Touched nodes",
    "Tarefas (1 commit cada)": "Tasks (1 commit each)",
    "Tarefas": "Tasks",
}

RELATIONS = {
    "parte_de": "part_of",
    "depende_de": "depends_on",
    "usa": "uses",
    "aplica_se_a": "applies_to",
    "implementada_em": "implemented_in",
    "decidida_em": "decided_in",
    "substitui": "replaces",
    "contradiz": "contradicts",
    "testada_por": "tested_by",
    "exemplo_de": "example_of",
    "mudou_em": "changed_in",
    "responsavel": "owned_by",
    "menciona": "mentions",
}

ROLE_TEMPLATES = {
    "dev": ("dev", frozenset({"17b164d804ac93f5"})),
    "qa": ("qa", frozenset({"32b0b66853e1a45f"})),
    "supervisor": (
        "supervisor",
        frozenset({"5a089576a85688f9", "943eae14e23dbe2c", "ab038a459819c100", "d92dbb8b7bf351d3", "fe14b834ce6cabcd"}),
    ),
    "revisor-pr": ("reviewer", frozenset({"0ffae6de15ffcf2f"})),
    "bibliotecaria": ("librarian", frozenset({"2df66bdec113859c"})),
}
"""Roles that factories got as copies of the 0.6 templates: new name and the hashes of every released version.
An untouched copy is replaced by the English template; an edited one keeps its text under the new name."""

CONNECT_OLD_NAMES = {
    "commands": (
        "df-demanda.md",
        "df-diagnostico.md",
        "df-equipe.md",
        "df-falar.md",
        "df-iniciar.md",
        "df-pausar.md",
        "df-retomar.md",
    ),
    "skills": (
        "dark-factory-configurar",
        "dark-factory-diagnosticar",
        "dark-factory-equipe",
        "dark-factory-operar",
    ),
}
"""Commands and skills that `connect` installed in 0.6 and earlier, under their old names."""

SKIPPED = frozenset({".git", ".runtime", "repo", "worktrees"})
LINK = re.compile(r"\[\[([^\]|#]+)")
RELATION_LINE = re.compile(r"^(\s*-\s*)([a-z_]+)(\s+\[\[)", re.MULTILINE)
HEADING = re.compile(r"^(#{2,3}) (.+?)[ \t]*$", re.MULTILINE)


class MigrationError(RuntimeError):
    """The factory cannot be migrated as it is (e.g. uncommitted changes)."""


@dataclass
class MigrationReport:
    moved: list[str] = field(default_factory=list)
    rewritten: list[str] = field(default_factory=list)
    connections: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.moved or self.rewritten or self.connections)


def needs_migration(root: Path) -> bool:
    """FACTORY.md still has the old keys, or old folders are still there."""
    factory_md = root / "FACTORY.md"
    if factory_md.exists() and {"nome", "repo_alvo"} & set(read_md(factory_md)[0]):
        return True
    return any((root / old).exists() for old, _ in FOLDERS) or any((root / old).is_dir() for old in LEGACY_FOLDERS)


def open_factory(root: Path) -> FactoryStore:
    """The one way to open a factory: migrates it first when it is still in the 0.6 format."""
    if needs_migration(root):
        migrate(root)
    return FactoryStore(root)


def migrate(root: Path, dry_run: bool = False, home: Path | None = None) -> MigrationReport:
    """Moves folders, rewrites files and .runtime, reinstalls old connections and commits. Idempotent."""
    root = root.expanduser().resolve()
    if not dry_run:
        _require_clean(root)
    report = MigrationReport()
    _move_folders(root, report, dry_run)
    _move_legacy(root, report, dry_run)
    _update_roles(root, report, dry_run)
    for path in _md_files(root):
        if _rewrite_md(root, path, dry_run):
            report.rewritten.append(str(path.relative_to(root)))
    for path in _runtime_files(root):
        if _rewrite_json(path, dry_run):
            report.rewritten.append(str(path.relative_to(root)))
    if not dry_run:
        _create_map(root, report)
    report.connections = _old_connections(home or Path.home(), dry_run)
    report.notices += _old_project_connections(root)
    if not dry_run and report.changed:
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
        _commit(root)
    return report


def _commit(root: Path) -> None:
    has_name = subprocess.run(["git", "-C", str(root), "config", "user.name"], capture_output=True, text=True)
    identity = (
        [] if has_name.stdout.strip() else ["-c", "user.name=dark_factory", "-c", "user.email=dark_factory@localhost"]
    )
    subprocess.run(
        ["git", "-C", str(root), *identity, "commit", "-q", "-m", COMMIT_MESSAGE], check=True, capture_output=True
    )


def _require_clean(root: Path) -> None:
    status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True)
    if status.stdout.strip():
        raise MigrationError(f"{root} has uncommitted changes: commit or discard them before migrating")


def _move(source: Path, destination: Path) -> None:
    """Moves a file or a folder, merging into a folder that already exists."""
    if source.is_dir() and destination.is_dir():
        for child in sorted(source.iterdir()):
            _move(child, destination / child.name)
        source.rmdir()
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.name == ".gitkeep":
        source.unlink()
        return
    source.replace(destination)


def _plan(report: MigrationReport, root: Path, source: Path, destination: Path, dry_run: bool) -> None:
    report.moved.append(f"{source.relative_to(root)} -> {destination.relative_to(root)}")
    if not dry_run:
        _move(source, destination)


def _move_folders(root: Path, report: MigrationReport, dry_run: bool) -> None:
    for old, new in FOLDERS:
        if (root / old).exists():
            _plan(report, root, root / old, root / new, dry_run)
    for tasks in sorted(root.glob("specs/*/tarefas")):
        _plan(report, root, tasks, tasks.with_name("tasks"), dry_run)
    for block in sorted(root.glob("specs/*/tasks/block")) + sorted(root.glob("specs/*/tarefas/block")):
        _plan(report, root, block, block.with_name("blocked"), dry_run)
    for folder in FILE_FOLDERS:
        base = root / folder
        for path in sorted(base.rglob("*")) if base.is_dir() else ():
            if path.name in FILES:
                _plan(report, root, path, path.with_name(FILES[path.name]), dry_run)


def _move_legacy(root: Path, report: MigrationReport, dry_run: bool) -> None:
    for old, new in LEGACY_FOLDERS.items():
        source = root / old
        if not source.is_dir():
            continue
        for file in sorted(source.glob("*.md")):
            destination = root / new / file.name
            if destination.exists():
                destination = destination.with_name(f"{file.stem}-{old}.md")
            report.moved.append(f"{old}/{file.name} -> {destination.relative_to(root)}")
            if dry_run:
                continue
            meta, body = read_md(file)
            if "tipo" not in meta and "kind" not in meta:
                meta["kind"] = "decision" if old == "adr" else "note"
            write_md(destination, meta, body)
            file.unlink()
        if not dry_run:
            shutil.rmtree(source)


def _update_roles(root: Path, report: MigrationReport, dry_run: bool) -> None:
    templates = resources.files("dark_factory.admin").joinpath("roles")
    for old, (new, hashes) in ROLE_TEMPLATES.items():
        source = root / "roles" / f"{old}.md"
        if not source.exists():
            continue
        destination = source.with_name(f"{new}.md")
        if hashlib.sha256(source.read_bytes()).hexdigest()[:16] in hashes:
            report.moved.append(f"roles/{old}.md -> English template roles/{new}.md")
            if not dry_run:
                source.unlink()
                destination.write_text(templates.joinpath(f"{new}.md").read_text(encoding="utf-8"), encoding="utf-8")
        else:
            report.notices.append(f"roles/{new}.md was edited by hand: its text stays as it was; review the tool names")
            if old != new:
                _plan(report, root, source, destination, dry_run)


def _create_map(root: Path, report: MigrationReport) -> None:
    map_md = root / "knowledge" / "MAP.md"
    if map_md.exists() or not (root / "FACTORY.md").exists():
        return
    name = read_md(root / "FACTORY.md")[0].get("name", root.name)
    write_md(map_md, {"kind": "map", "title": f"Map of {name}"}, INITIAL_MAP)
    report.moved.append("knowledge/MAP.md created")


def _md_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(root.iterdir()):
        if path.name in SKIPPED:
            continue
        if path.is_dir():
            found.extend(_md_files(path))
        elif path.suffix == ".md":
            found.append(path)
    return found


def _runtime_files(root: Path) -> list[Path]:
    runtime = root / ".runtime"
    return sorted(p for p in runtime.rglob("*") if p.suffix in (".json", ".jsonl")) if runtime.is_dir() else []


def convert(data: Any, key: str | None = None) -> Any:
    """Old keys and values -> new ones, at any depth; values are looked up by their new key."""
    if isinstance(data, dict) and key == "prices_usd_per_mtok":
        return {model: {PRICE_KEYS.get(k, k): v for k, v in (p or {}).items()} for model, p in data.items()}
    if isinstance(data, dict):
        out: dict[Any, Any] = {}
        for k, v in data.items():
            new_key = KEYS.get(k, k) if isinstance(k, str) else k
            out[new_key] = v if new_key in OPAQUE_KEYS else convert(v, new_key)
        return out
    if isinstance(data, list):
        return [convert(v, key) for v in data]
    if isinstance(data, str) and key in VALUES:
        return VALUES[key].get(data, data)
    return data


def _link(target: str) -> str:
    parts = target.strip().split("/")
    last = "MAP" if parts[-1] == "MAPA" else parts[-1]
    return "/".join([PATH_SEGMENTS.get(p, p) for p in parts[:-1]] + [last])


def convert_body(body: str) -> str:
    """Headings, typed relations and the folders inside knowledge links."""
    body = HEADING.sub(lambda m: f"{m.group(1)} {HEADINGS.get(m.group(2), m.group(2))}", body)
    body = LINK.sub(lambda m: f"[[{_link(m.group(1))}", body)
    return RELATION_LINE.sub(lambda m: f"{m.group(1)}{RELATIONS.get(m.group(2), m.group(2))}{m.group(3)}", body)


def _rewrite_md(root: Path, path: Path, dry_run: bool) -> bool:
    try:
        meta, body = read_md(path)
    except (OSError, ValueError) as exc:
        log.warning("migration: %s left as it is (%s)", path, exc)
        return False
    new_meta = convert(meta)
    if "data" in new_meta and "updated_at" not in new_meta:  # ADR date of 0.6; "data" is never a new md key
        new_meta["updated_at"] = new_meta.pop("data")
    if path == root / "FACTORY.md" and new_meta:
        new_meta.setdefault("language", "pt-BR")
    new_body = convert_body(body)
    if new_meta == meta and new_body == body:
        return False
    if not dry_run:
        if new_meta:
            write_md(path, new_meta, new_body)
        else:
            path.write_text(new_body.rstrip() + "\n", encoding="utf-8")
    return True


def _rewrite_json(path: Path, dry_run: bool) -> bool:
    text = path.read_text(encoding="utf-8")
    try:
        if path.suffix == ".jsonl":
            records = [json.loads(line) for line in text.splitlines() if line.strip()]
            new = "".join(json.dumps(convert(r), ensure_ascii=False) + "\n" for r in records)
        else:
            new = json.dumps(convert(json.loads(text)), ensure_ascii=False, indent=1)
    except ValueError as exc:
        log.warning("migration: %s left as it is (%s)", path, exc)
        return False
    if new.strip() == text.strip():
        return False
    if not dry_run:
        path.write_text(new, encoding="utf-8")
    return True


def _old_connections(home: Path, dry_run: bool) -> list[str]:
    """Claude Code or Cursor with the old commands or skills: the new ones are installed there."""
    from dark_factory.admin.connect import TOOLS, install_files

    found: list[str] = []
    for target, tool in TOOLS.items():
        destination = home / tool.user_folder
        if _has_old_names(destination):
            found.append(str(destination))
            if not dry_run:
                install_files(target, destination)
    return found


def _old_project_connections(root: Path) -> list[str]:
    """A per-project install (connect --project) in the target repository is only reported: the migration does not
    write into the user's repository."""
    from dark_factory.admin.connect import TOOLS

    meta, _ = read_md(root / "FACTORY.md")
    value = str(meta.get("target_repo") or "")
    repo = Path(value).expanduser()
    if not value or not repo.is_dir():
        return []
    return [
        f"{repo / tool.user_folder} has the old skills and commands: run dark-factory connect {target} --project {repo}"
        for target, tool in TOOLS.items()
        if _has_old_names(repo / tool.user_folder)
    ]


def _has_old_names(destination: Path) -> bool:
    old = [destination / "commands" / n for n in CONNECT_OLD_NAMES["commands"]]
    old += [destination / "skills" / n for n in CONNECT_OLD_NAMES["skills"]]
    return any(p.exists() for p in old)
