from __future__ import annotations

from dataclasses import dataclass
from importlib import resources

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


def regras_da_fabrica() -> str:
    return resources.files("dark_factory.prompting").joinpath("templates/regras_fabrica.md").read_text(encoding="utf-8")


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
        f"# Quem você é\n\nVocê é **{p.nome}**, {p.funcao}. Seu identificador é `{p.uuid}`.\n\n{p.quem_sou}".rstrip(),
        f"## Sua equipe\n{_equipe(ctx)}",
        f"## Habilidades declaradas\nSkills: {', '.join(p.skills) or '—'}. MCPs: {', '.join(p.mcps) or '—'}.",
        f"# Seu agente-base: {ctx.agente.nome}\n\n{ctx.agente.corpo.strip()}",
        f"# Sua memória\n\n{ctx.memoria.strip() or '(ainda vazia)'}",
    ]
    if ctx.handoff:
        partes.append(
            f"# Continuação\n\nSua sessão anterior foi renovada por limite de contexto. Handoff:\n\n{ctx.handoff}"
        )
    return "\n\n---\n\n".join(partes) + "\n"
