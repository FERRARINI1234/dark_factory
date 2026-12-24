"""Cérebro: busca, vizinhos, caminho e o pacote de contexto com limite de tokens."""

from __future__ import annotations

from dark_factory.brain.consulta import Indice, caminho, contexto, tokens, vizinhos
from dark_factory.brain.grafo import Grafo
from dark_factory.brain.nota import ler_nota

NOTAS = {
    "negocio/regras/RN-0001": (
        "---\ntipo: regra\ntitulo: Desconto progressivo\ndescricao: Pedidos acima de 100 unidades ganham 5%.\n"
        "tags: [preço]\n---\nVale para o atacado.\n\n## Relações\n- aplica_se_a [[negocio/entidades/pedido]]\n"
        "- implementada_em [[codigo/vendas-preco]]\n"
    ),
    "negocio/entidades/pedido": "---\ntipo: entidade\n---\n# Pedido\n\nCabeçalho e itens de uma venda.\n",
    "codigo/vendas-preco": (
        "---\ntipo: modulo\n---\n# vendas/preco.py\n\nCalcula o preço final.\n\n## Relações\n"
        "- testada_por [[codigo/testes-preco]]\n"
    ),
    "codigo/testes-preco": "---\ntipo: modulo\n---\n# tests/test_preco.py\n",
    "operacao/deploy": "# Deploy\n\nSobe a API com make deploy.\n",
    "padroes/nomes": "# Nomes\n\nFunções em snake_case. Nada de conjunção no nome.\n",
}


def _grafo() -> Grafo:
    return Grafo.montar(ler_nota(t, i) for i, t in NOTAS.items())


def test_busca_acha_pelo_termo_raro_e_ignora_acentos_e_maiusculas() -> None:
    achados = Indice(_grafo()).buscar("PRECO do atacado")
    assert achados[0].id == "negocio/regras/RN-0001"
    assert "atacado" in achados[0].trecho


def test_busca_filtra_por_tipo_e_por_regiao() -> None:
    indice = Indice(_grafo())
    assert indice.buscar("calcula preço", tipo="modulo")[0].id == "codigo/vendas-preco"
    assert {a.tipo for a in indice.buscar("preço", tipo="modulo")} == {"modulo"}
    assert indice.buscar("deploy", regiao="negocio") == []


def test_busca_sem_termos_uteis_nao_devolve_nada() -> None:
    assert Indice(_grafo()).buscar("de o a") == []


def test_centralidade_desempata_a_favor_do_no_mais_ligado() -> None:
    g = Grafo.montar(
        [
            ler_nota("# Cliente\n\ncadastro", "hub"),
            ler_nota("# Cliente\n\ncadastro", "solto"),
            ler_nota("[[hub]]", "x"),
            ler_nota("[[hub]]", "y"),
        ]
    )
    assert [a.id for a in Indice(g).buscar("cliente cadastro")][:2] == ["hub", "solto"]


def test_vizinhos_em_qualquer_direcao_por_profundidade_e_por_relacao() -> None:
    g = _grafo()
    um = {v.id for v in vizinhos(g, "codigo/vendas-preco")}
    assert um == {"negocio/regras/RN-0001", "codigo/testes-preco"}
    dois = {v.id: v.distancia for v in vizinhos(g, "codigo/testes-preco", profundidade=2)}
    assert dois == {"codigo/vendas-preco": 1, "negocio/regras/RN-0001": 2}
    so_aplica = [v.id for v in vizinhos(g, "negocio/regras/RN-0001", relacao="aplica_se_a")]
    assert so_aplica == ["negocio/entidades/pedido"]


def test_caminho_mais_curto_entre_regra_e_teste() -> None:
    passos = caminho(_grafo(), "negocio/entidades/pedido", "codigo/testes-preco")
    assert passos is not None
    assert [a.tipo for a in passos] == ["aplica_se_a", "implementada_em", "testada_por"]
    assert caminho(_grafo(), "operacao/deploy", "padroes/nomes") is None


def test_contexto_traz_achados_e_vizinhos_dentro_do_limite() -> None:
    texto = contexto(Indice(_grafo()), "desconto no preço")
    assert "Desconto progressivo" in texto and "`codigo/vendas-preco`" in texto
    assert "implementada_em → `codigo/vendas-preco`" in texto

    curto = contexto(Indice(_grafo()), "desconto no preço", limite_tokens=60)
    assert tokens(curto) < 120
    assert "Também relacionados" in curto


def test_contexto_sem_achados_diz_que_nao_ha_nada() -> None:
    assert contexto(Indice(_grafo()), "kubernetes").startswith("Nada no cérebro")
