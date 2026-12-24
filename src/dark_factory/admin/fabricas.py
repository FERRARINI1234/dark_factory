from __future__ import annotations

import secrets
import shutil
from dataclasses import replace
from importlib import resources
from pathlib import Path

from dark_factory.admin.modelos import aplicar_modelo, carregar_modelo
from dark_factory.admin.service import AdminService
from dark_factory.domain.models import CatalogoAgentes, Fabrica, Gate, Provedor
from dark_factory.git_svc.worktrees import Worktrees
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore

MODELO_SUPERVISOR = "claude-opus-5-6"
MODELO_REVISOR = "claude-sonnet-5-6"


def caminho_token_admin() -> Path:
    return registry.home() / "admin.token"


def token_admin(novo: bool = False) -> str:
    """Token do MCP de administração, guardado com permissão 0600 em DARK_FACTORY_HOME."""
    arq = caminho_token_admin()
    if arq.exists() and not novo:
        return arq.read_text(encoding="utf-8").strip()
    arq.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    arq.write_text(token, encoding="utf-8")
    arq.chmod(0o600)
    return token


def _copiar_modelos_de_agente(destino: Path) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    pasta = resources.files("dark_factory.admin").joinpath("templates")
    for nome in ("supervisor.md", "revisor-pr.md"):
        alvo = destino / nome
        if not alvo.exists():
            with resources.as_file(pasta.joinpath(nome)) as origem:
                shutil.copyfile(origem, alvo)


async def criar_fabrica(
    raiz: Path,
    nome: str,
    repo_alvo: str,
    branch_base: str = "main",
    catalogos: tuple[CatalogoAgentes, ...] = (),
    teto_gasto_usd: float | None = None,
    gate: str | None = None,
    modelo: str | None = None,
) -> FactoryStore:
    """Estrutura em arquivos + git próprio, clone bare do alvo e a equipe: a de um modelo (feature, bugfix,
    refatoracao) ou, sem modelo, só o Supervisor e o Revisor de PR."""
    if modelo:
        carregar_modelo(modelo)
    raiz = raiz.expanduser().resolve()
    if (raiz / "FACTORY.md").exists():
        raise FileExistsError(f"já existe uma fábrica em {raiz}")
    store = FactoryStore.criar(
        Fabrica(
            raiz=raiz,
            nome=nome,
            repo_alvo=repo_alvo,
            branch_base=branch_base,
            catalogos_agentes=catalogos,
            teto_gasto_usd=teto_gasto_usd,
        )
    )
    _copiar_modelos_de_agente(raiz / "agentes")
    if modelo:
        aplicar_modelo(store, modelo)
    else:
        _equipe_minima(store)
    if gate:
        store.salvar_fabrica(replace(store.carregar_fabrica(), gates=Gate(gate)))
        store.commit("fábrica: gate")
    await Worktrees(raiz).clonar(repo_alvo)
    registry.registrar_fabrica(raiz)
    return store


def _equipe_minima(store: FactoryStore) -> None:
    admin = AdminService(store)
    supervisor = admin.criar_persona(
        nome="Supervisor",
        funcao="Supervisor da fábrica",
        provedor=Provedor.CLAUDE.value,
        modelo=MODELO_SUPERVISOR,
        agente_base="supervisor",
        pode_criar_personas=True,
        max_subordinados=8,
        quem_sou="Coordeno a fábrica: transformo demandas em specs, monto a equipe e garanto a entrega.",
    )
    revisor = admin.criar_persona(
        nome="Revisor",
        funcao="Revisor de PR",
        provedor=Provedor.CLAUDE.value,
        modelo=MODELO_REVISOR,
        agente_base="revisor-pr",
        superior=supervisor.uuid,
        quem_sou="Reviso o PR da spec inteira antes do merge, com critério e sem gosto pessoal.",
    )
    store.salvar_fabrica(
        replace(
            store.carregar_fabrica(),
            supervisor=supervisor.uuid,
            revisor_pr=revisor.uuid,
        )
    )
    store.commit("fábrica: Supervisor e Revisor de PR")


def resolver_fabrica(referencia: str | None) -> FactoryStore:
    """Por caminho, por nome registrado, ou a única registrada."""
    if referencia and (Path(referencia).expanduser() / "FACTORY.md").exists():
        return FactoryStore(Path(referencia).expanduser().resolve())
    registradas = [FactoryStore(p) for p in registry.carregar().fabricas if (p / "FACTORY.md").exists()]
    if referencia:
        for s in registradas:
            if s.carregar_fabrica().nome.lower() == referencia.lower():
                return s
        raise LookupError(f"fábrica '{referencia}' não encontrada")
    if len(registradas) == 1:
        return registradas[0]
    raise LookupError("informe --fabrica (nenhuma ou várias fábricas registradas)")
