"""Painel de várias fábricas, só leitura: o que cada uma está fazendo, o que espera o dono e quanto gastou.

As specs vêm dos arquivos de cada fábrica (a fonte da verdade, no ar ou não); situação, personas travadas e
gasto ao vivo vêm da API do serve, quando ele está no ar.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from importlib import resources
from typing import Any

import httpx

from dark_factory.admin.roteamento import registradas
from dark_factory.domain.models import StatusSpec
from dark_factory.orchestrator.processos import RegistroServe
from dark_factory.store.factory_store import FactoryStore
from dark_factory.telemetry.index import Telemetria

ENCERRADAS = (StatusSpec.MERGEADA, StatusSpec.ARQUIVADA)
PRAZO_S = 2.0


@dataclass
class ResumoFabrica:
    nome: str
    raiz: str
    situacao: str  # no ar | pausada | parada | sem resposta
    specs_abertas: int = 0
    aguardando_dono: list[str] = field(default_factory=list)
    bloqueadas_orcamento: list[str] = field(default_factory=list)
    travadas: list[str] = field(default_factory=list)
    custo_usd: float = 0.0
    teto_usd: float | None = None
    url: str | None = None
    motivo: str | None = None


def resumir(store: FactoryStore, cliente: httpx.Client) -> ResumoFabrica:
    f = store.carregar_fabrica()
    abertas = [s for s in store.listar_specs() if s.status not in ENCERRADAS]
    resumo = ResumoFabrica(
        nome=f.nome,
        raiz=str(store.raiz),
        situacao="parada",
        specs_abertas=len(abertas),
        aguardando_dono=[s.id for s in abertas if s.status is StatusSpec.AGUARDANDO_DONO],
        bloqueadas_orcamento=[s.id for s in abertas if s.bloqueada_orcamento],
        teto_usd=f.teto_gasto_usd,
    )
    ativo = RegistroServe(store.runtime).ativo()
    if ativo is None:
        resumo.custo_usd = round(Telemetria.carregar(store.runtime).custo_total, 4)
        return resumo
    resumo.url = f"http://127.0.0.1:{ativo.porta}"
    try:
        fabrica = cliente.get(f"{resumo.url}/api/fabrica").json()
        personas = cliente.get(f"{resumo.url}/api/personas").json()
    except (httpx.HTTPError, ValueError):
        resumo.situacao = "sem resposta"
        resumo.custo_usd = round(Telemetria.carregar(store.runtime).custo_total, 4)
        return resumo
    resumo.situacao = "pausada" if fabrica.get("pausada") else "no ar"
    resumo.motivo = fabrica.get("motivo")
    resumo.custo_usd = float(fabrica.get("custo_total_usd") or 0.0)
    resumo.teto_usd = fabrica.get("teto_gasto_usd")
    resumo.travadas = [p["nome"] for p in personas if (p.get("estado") or {}).get("status") == "travada"]
    return resumo


def resumo_do_conjunto(lojas: list[FactoryStore] | None = None) -> dict[str, Any]:
    with httpx.Client(timeout=PRAZO_S) as cliente:
        fabricas = [resumir(s, cliente) for s in (lojas if lojas is not None else registradas())]
    return {
        "fabricas": [asdict(r) for r in fabricas],
        "total": {
            "custo_usd": round(sum(r.custo_usd for r in fabricas), 4),
            "specs_abertas": sum(r.specs_abertas for r in fabricas),
            "aguardando_dono": sum(len(r.aguardando_dono) for r in fabricas),
            "travadas": sum(len(r.travadas) for r in fabricas),
            "no_ar": sum(r.situacao in ("no ar", "pausada") for r in fabricas),
        },
    }


def tabela(conjunto: dict[str, Any]) -> str:
    """O conjunto em texto, para `status --fabricas` e o `/df-status` sem fábrica definida."""
    linhas = []
    for r in conjunto["fabricas"]:
        avisos = [
            f"aguardando dono: {', '.join(r['aguardando_dono'])}" if r["aguardando_dono"] else "",
            f"travadas: {', '.join(r['travadas'])}" if r["travadas"] else "",
            f"bloqueadas pelo teto: {', '.join(r['bloqueadas_orcamento'])}" if r["bloqueadas_orcamento"] else "",
        ]
        teto = f" de US$ {r['teto_usd']:g}" if r["teto_usd"] else ""
        extra = " · ".join(a for a in avisos if a)
        linhas.append(
            f"- {r['nome']} · {r['situacao']} · {r['specs_abertas']} specs abertas · US$ {r['custo_usd']:.2f}{teto}"
            + (f" · {extra}" if extra else "")
            + (f" · {r['url']}" if r["url"] else "")
        )
    t = conjunto["total"]
    linhas.append(
        f"Total: {len(conjunto['fabricas'])} fábricas ({t['no_ar']} no ar) · {t['specs_abertas']} specs abertas · "
        f"{t['aguardando_dono']} aguardando o dono · {t['travadas']} travadas · US$ {t['custo_usd']:.2f}"
    )
    return "\n".join(linhas)


def pagina() -> str:
    return resources.files("dark_factory.admin").joinpath("painel.html").read_text(encoding="utf-8")


def criar_app_painel() -> Any:
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    app = FastAPI(title="dark_factory · painel")

    @app.get("/", response_class=HTMLResponse)
    def inicio() -> str:
        return pagina()

    @app.get("/api/painel")
    def painel() -> dict[str, Any]:
        return resumo_do_conjunto()

    return app
