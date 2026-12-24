from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable

from dark_factory.catalog.agents import AgenteBase
from dark_factory.domain.models import Persona


@dataclass(frozen=True, slots=True)
class ContextoSessao:
    persona: Persona
    agente: AgenteBase
    memoria: str
    chefe: Persona | None
    subordinados: tuple[Persona, ...]
    handoff: str | None = None
    mapa: str = ""


LIMITE_MAPA = 6000
"""O mapa entra inteiro no prompt de toda persona: acima disso, é cortado com aviso (mantenha-o curto)."""


def _templates() -> Traversable:
    return resources.files("dark_factory.prompting").joinpath("templates")


def regras_da_fabrica() -> str:
    return _templates().joinpath("regras_fabrica.md").read_text(encoding="utf-8")


def habilidades_embutidas() -> dict[str, str]:
    """Habilidades que a própria fábrica fornece (ex.: cerebro-curar), pelo nome."""
    pasta = _templates().joinpath("habilidades")
    return {
        a.name.removesuffix(".md"): a.read_text(encoding="utf-8") for a in pasta.iterdir() if a.name.endswith(".md")
    }


def _mapa(texto: str) -> str:
    texto = texto.strip()
    if not texto:
        return "# Mapa do cérebro\n\n(ainda vazio: a primeira demanda monta o cérebro)"
    if len(texto) > LIMITE_MAPA:
        texto = texto[:LIMITE_MAPA].rsplit("\n", 1)[0] + "\n\n(mapa cortado: leia o resto com cerebro_ler MAPA)"
    return f"# Mapa do cérebro\n\n{texto}"


def _equipe(ctx: ContextoSessao) -> str:
    chefe = f"{ctx.chefe.nome} ({ctx.chefe.funcao})" if ctx.chefe else "nenhum — você é o topo (Supervisor)"
    subs = ", ".join(f"{s.nome} ({s.funcao})" for s in ctx.subordinados) or "nenhum"
    criar = "pode" if ctx.persona.pode_criar_personas else "não pode"
    limite = f" (máximo {ctx.persona.max_subordinados} subordinados)" if ctx.persona.pode_criar_personas else ""
    return f"- Chefe: {chefe}\n- Subordinados: {subs}\n- Você {criar} contratar novas personas{limite}."


def compor_contexto(ctx: ContextoSessao) -> str:
    p = ctx.persona
    partes = [
        regras_da_fabrica(),
        f"# Quem você é\n\nVocê é **{p.nome}**, {p.funcao}. Seu identificador é `{p.uuid}`.\n\n{p.quem_sou}".rstrip()
        + (f"\n\n## Sua personalidade\n{p.personalidade.strip()}" if p.personalidade.strip() else ""),
        f"## Sua equipe\n{_equipe(ctx)}",
        f"## Habilidades declaradas\nSkills: {', '.join(p.skills) or '—'}. MCPs: {', '.join(p.mcps) or '—'}.",
        f"# Seu agente-base: {ctx.agente.nome}\n\n{ctx.agente.corpo.strip()}",
        f"# Sua memória\n\n{ctx.memoria.strip() or '(ainda vazia)'}",
    ]
    embutidas = habilidades_embutidas()
    partes.extend(embutidas[nome].strip() for nome in p.skills if nome in embutidas)
    partes.append(_mapa(ctx.mapa))
    if ctx.handoff:
        partes.append(
            f"# Continuação\n\nSua sessão anterior foi renovada por limite de contexto. Handoff:\n\n{ctx.handoff}"
        )
    return "\n\n---\n\n".join(partes) + "\n"
