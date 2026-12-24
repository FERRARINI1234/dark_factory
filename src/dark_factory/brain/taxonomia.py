"""Vocabulário fechado do cérebro: tipos de nota, relações e onde cada tipo mora."""

from __future__ import annotations

PASTA_POR_TIPO: dict[str, str] = {
    "mapa": "",
    "glossario": "negocio",
    "entidade": "negocio/entidades",
    "regra": "negocio/regras",
    "indicador": "negocio/indicadores",
    "componente": "arquitetura/componentes",
    "integracao": "arquitetura/integracoes",
    "decisao": "arquitetura/decisoes",
    "padrao": "padroes",
    "runbook": "operacao",
    "modulo": "codigo",
    "spec": "historico",
    "persona": "personas",
    "nota": "notas",
}
TIPOS = frozenset(PASTA_POR_TIPO)

RELACOES = frozenset(
    {
        "parte_de",
        "depende_de",
        "usa",
        "aplica_se_a",
        "implementada_em",
        "decidida_em",
        "substitui",
        "contradiz",
        "testada_por",
        "exemplo_de",
        "mudou_em",
        "responsavel",
        "menciona",
    }
)
CONFIANCAS = frozenset({"verificada", "inferida", "a_confirmar"})

REGIOES_DO_CEREBRO = ("negocio", "arquitetura", "padroes", "operacao", "codigo", "historico", "notas")
