"""Memória pessoal em quatro seções, consolidação e personalidade da persona no PERSONA.md e no prompt."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Fabrica
from dark_factory.store.factory_store import SECOES_MEMORIA, FactoryStore
from dark_factory.store.frontmatter_io import gravar_md
from tests.support.equipe import persona

UUID = "7f3c9a1e-0000-0000-0000-000000000009"


@pytest.fixture
def loja(tmp_path: Path) -> FactoryStore:
    loja = FactoryStore.criar(Fabrica(raiz=tmp_path / "fab", nome="Teste", repo_alvo="/tmp/alvo.git"))
    loja.salvar_persona(persona("Bia", UUID, funcao="Dev"))
    return loja


def test_memoria_nova_nasce_com_as_quatro_secoes(loja: FactoryStore) -> None:
    memoria = loja.ler_memoria(UUID)
    assert [ln.removeprefix("## ") for ln in memoria.splitlines() if ln.startswith("## ")] == list(SECOES_MEMORIA)


def test_aprendizado_entra_na_secao_pedida_e_fica_la(loja: FactoryStore) -> None:
    loja.acrescentar_memoria(UUID, "Rode os testes com uv.", "Aprendizados")
    loja.acrescentar_memoria(UUID, "O dono prefere PRs pequenos.", "Preferências do dono")
    loja.acrescentar_memoria(UUID, "Não use rebase --abort.", "Erros a evitar")
    memoria = loja.ler_memoria(UUID)
    secoes = memoria.split("## ")
    assert "O dono prefere PRs pequenos." in next(s for s in secoes if s.startswith("Preferências do dono"))
    assert "Não use rebase --abort." in next(s for s in secoes if s.startswith("Erros a evitar"))
    assert "Rode os testes com uv." in next(s for s in secoes if s.startswith("Aprendizados"))
    with pytest.raises(ValueError, match="não existe"):
        loja.acrescentar_memoria(UUID, "x", "Fofocas")


def test_memoria_antiga_so_com_aprendizados_ganha_a_secao_que_faltava(loja: FactoryStore) -> None:
    pasta = next((loja.raiz / "personas").glob(f"{UUID}-*"))
    gravar_md(pasta / "MEMORIA.md", {"persona": UUID}, "## Aprendizados\n- (2026-01-01) velho\n")
    loja.acrescentar_memoria(UUID, "novo erro", "Erros a evitar")
    memoria = loja.ler_memoria(UUID)
    assert "velho" in memoria and memoria.index("## Aprendizados") < memoria.index("## Erros a evitar")


def test_reescrever_memoria_mantem_as_secoes_mesmo_se_faltarem(loja: FactoryStore) -> None:
    linhas = loja.reescrever_memoria(UUID, "## Aprendizados\n- só o essencial\n")
    memoria = loja.ler_memoria(UUID)
    assert all(f"## {s}" in memoria for s in SECOES_MEMORIA) and "só o essencial" in memoria
    assert linhas == len(memoria.splitlines())


def test_personalidade_vai_para_o_persona_md_e_volta(loja: FactoryStore) -> None:
    p = replace(loja.obter_persona(UUID), personalidade="Tom: direto.\nValores: simplicidade.")
    pasta = loja.salvar_persona(p)
    assert "## Personalidade\nTom: direto." in (pasta / "PERSONA.md").read_text()
    assert loja.obter_persona(UUID).personalidade == "Tom: direto.\nValores: simplicidade."
    loja.salvar_persona(replace(p, personalidade=""))
    assert "## Personalidade" not in (pasta / "PERSONA.md").read_text()
