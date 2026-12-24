"""Primeira execução: detecta o que dá para detectar e cria uma fábrica pronta para receber demandas.

`detectar` não cria nada: devolve o que um assistente (Claude Code ou Cursor, pelo `/df-iniciar`) precisa para
conversar com o usuário. `Plano` junta as respostas; `executar` cria a fábrica a partir dele.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dark_factory.admin.fabricas import criar_fabrica
from dark_factory.admin.modelos import listar_modelos
from dark_factory.admin.service import AdminService
from dark_factory.domain.models import Gate
from dark_factory.providers.isolamento import Nivel, verificar_sandbox_disponivel
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.pricing import modelos_sugeridos

GATES_POR_ARQUIVO = (
    ("pyproject.toml", ("uv run pytest -q", "pytest -q")),
    ("package.json", ("npm test", "pnpm test")),
    ("go.mod", ("go test ./...",)),
    ("Cargo.toml", ("cargo test",)),
    ("Makefile", ("make test",)),
)
CLIS = (
    ("claude", ("claude", "--version")),
    ("cursor", ("agent", "--version")),
    ("opencode", ("opencode", "--version")),
    ("gh", ("gh", "--version")),
)
TETO_PADRAO = 20.0
MODELO_PADRAO = "feature"
DEMANDA_EXEMPLO = (
    "Exemplo: explicar no README como rodar os testes",
    "Acrescente ao README uma seção curta que explique como instalar as dependências e rodar os testes. "
    "É uma demanda de exemplo para ver a fábrica trabalhar de ponta a ponta.",
)


@dataclass(frozen=True, slots=True)
class Plano:
    repo: str
    nome: str
    pasta: Path
    modelo: str = MODELO_PADRAO
    gate: str | None = None
    teto: float | None = TETO_PADRAO
    isolamento: str = Nivel.REGRAS.value
    branch: str = "main"
    conectar: str = "nenhum"
    demanda_exemplo: bool = False


def arquivos_da_raiz(repo: str) -> list[str]:
    """Nomes na raiz do repositório alvo, quando ele é local (pasta comum, clone ou repositório bare)."""
    pasta = Path(repo).expanduser()
    if not pasta.is_dir():
        return []
    saida = subprocess.run(
        ["git", "-C", str(pasta), "ls-tree", "--name-only", "HEAD"], capture_output=True, text=True, check=False
    )
    return saida.stdout.split() if saida.returncode == 0 else sorted(a.name for a in pasta.iterdir())


def gates_para(arquivos: list[str]) -> list[str]:
    """Comandos de teste sugeridos pelos arquivos da raiz; o primeiro é o recomendado."""
    return [g for arquivo, gates in GATES_POR_ARQUIVO if arquivo in arquivos for g in gates]


def nome_do_repo(repo: str) -> str:
    base = repo.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git")
    return base or "fabrica"


def pasta_padrao(nome: str) -> Path:
    return Path.home() / "fabricas" / (re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-") or "fabrica")


def versao_da_cli(args: tuple[str, ...]) -> str | None:
    if not shutil.which(args[0]):
        return None
    try:
        saida = subprocess.run(list(args), capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return saida.splitlines()[0] if saida else args[0]


def conectar_padrao(clis: dict[str, str | None]) -> str:
    return "claude" if clis.get("claude") else "cursor" if clis.get("cursor") else "nenhum"


def detectar(repo: str | None) -> dict[str, Any]:
    """Tudo o que o assistente precisa para conversar, sem criar nada."""
    alvo = repo or (str(Path.cwd()) if (Path.cwd() / ".git").exists() else None)
    gates = gates_para(arquivos_da_raiz(alvo)) if alvo else []
    clis = {nome: versao_da_cli(args) for nome, args in CLIS}
    nome = nome_do_repo(alvo) if alvo else None
    return {
        "repo": alvo,
        "gates": gates,
        "clis": clis,
        "modelos_de_equipe": [{"nome": m.nome, "descricao": m.descricao} for m in listar_modelos()],
        "modelos_llm": modelos_sugeridos(),
        "sandbox": verificar_sandbox_disponivel() or "disponível",
        "isolamentos": [n.value for n in Nivel],
        "fabricas": [{"raiz": str(r), "existe": (r / "FACTORY.md").exists()} for r in registry.carregar().fabricas],
        "padroes": {
            "nome": nome,
            "pasta": str(pasta_padrao(nome)) if nome else None,
            "modelo": MODELO_PADRAO,
            "gate": gates[0] if gates else None,
            "teto": TETO_PADRAO,
            "isolamento": Nivel.REGRAS.value,
            "conectar": conectar_padrao(clis),
        },
    }


async def executar(plano: Plano) -> FactoryStore:
    """Cria a fábrica do plano. Sem gate e com o alvo remoto, detecta o gate no clone recém-feito."""
    store = await criar_fabrica(
        plano.pasta, plano.nome, plano.repo, plano.branch, (), plano.teto, plano.gate, plano.modelo
    )
    f = store.carregar_fabrica()
    gate = plano.gate or next(iter(gates_para(arquivos_da_raiz(str(store.raiz / "repo")))), None)
    mudancas: dict[str, Any] = {}
    if gate and f.gates is None:
        mudancas["gates"] = Gate(gate)
    if plano.isolamento != f.isolamento:
        mudancas["isolamento"] = plano.isolamento
    if mudancas:
        store.salvar_fabrica(replace(f, **mudancas))
        store.commit("quickstart: gate e isolamento")
    if plano.demanda_exemplo:
        AdminService(store).registrar_demanda(*DEMANDA_EXEMPLO, origem="quickstart")
    return store
