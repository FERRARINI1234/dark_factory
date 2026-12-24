"""FactoryStore: o estado da fábrica em arquivos `.md` versionados num git próprio."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dark_factory.domain.models import (
    Demanda,
    Fabrica,
    Gate,
    Persona,
    Spec,
    StatusSpec,
    StatusTarefa,
    Tarefa,
)
from dark_factory.domain.states import TransicaoInvalida
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora
from tests.support.equipe import persona


@pytest.fixture
def loja(tmp_path: Path) -> FactoryStore:
    """Fábrica vazia (sem personas nem repositório clonado)."""
    return FactoryStore.criar(Fabrica(raiz=tmp_path / "fab", nome="Teste", repo_alvo="/tmp/alvo.git"))


UUID_DIEGO = "7f3c9a1e-0000-0000-0000-000000000001"


def _persona(**campos: Any) -> Persona:
    return persona("Diego", UUID_DIEGO, funcao="Engenheiro de Dados", skills=("python",), quem_sou="Direto.", **campos)


def _spec(loja: FactoryStore) -> Spec:
    spec_id = loja.proximo_id_spec()
    spec = Spec(
        id=spec_id,
        titulo="Núcleo da fábrica",
        status=StatusSpec.EM_ANDAMENTO,
        supervisor=None,
        dono=None,
        criada_em=agora(),
        pasta=FactoryStore.pasta_para_spec(spec_id, "Núcleo da fábrica"),
        corpo="## Demanda\nx\n",
    )
    loja.salvar_spec(spec)
    return spec


def test_criar_fabrica_gera_as_pastas_e_um_git_que_ignora_repo_e_runtime(loja: FactoryStore) -> None:
    raiz = loja.raiz
    assert (raiz / ".git").is_dir()
    assert (raiz / ".gitignore").read_text() == "repo/\nworktrees/\n.runtime/\n"
    for pasta in ("personas", "specs", "cerebro", "demandas/entrada", "agentes"):
        assert (raiz / pasta).is_dir()
    assert "tipo: mapa" in (raiz / "cerebro" / "MAPA.md").read_text()
    assert loja.carregar_fabrica().nome == "Teste"


def test_persona_salva_em_pasta_propria_com_tres_arquivos_e_volta_igual(loja: FactoryStore) -> None:
    pasta = loja.salvar_persona(_persona())
    assert pasta.name == "7f3c9a1e-0000-0000-0000-000000000001-diego"
    assert {p.name for p in pasta.iterdir()} == {"PERSONA.md", "MEMORIA.md", "TAREFAS.md"}
    lida = loja.obter_persona(_persona().uuid)
    assert lida == _persona()


def test_editar_persona_preserva_a_memoria(loja: FactoryStore) -> None:
    loja.salvar_persona(_persona())
    loja.acrescentar_memoria(_persona().uuid, "O repo usa uv.")
    loja.salvar_persona(_persona(modelo="claude-sonnet-5-6"))
    assert loja.obter_persona(_persona().uuid).modelo == "claude-sonnet-5-6"
    assert "O repo usa uv." in loja.ler_memoria(_persona().uuid)


def test_obter_persona_inexistente_e_nao_encontrado(loja: FactoryStore) -> None:
    with pytest.raises(NaoEncontrado):
        loja.obter_persona("nao-existe")


def test_ids_de_spec_sao_sequenciais(loja: FactoryStore) -> None:
    assert _spec(loja).id == "SPEC-001"
    assert _spec(loja).id == "SPEC-002"


def test_status_da_tarefa_e_a_pasta_onde_ela_mora(loja: FactoryStore) -> None:
    """`specs/<spec>/tarefas/<status>/T-NN-*.md`: mudar o status move o arquivo."""
    spec = _spec(loja)
    tarefa = Tarefa(id=loja.proximo_id_tarefa(spec.id), spec=spec.id, titulo="Parser", status=StatusTarefa.TODO)
    loja.salvar_tarefa(tarefa)
    base = loja.raiz / "specs" / spec.pasta / "tarefas"
    assert len(list((base / "todo").glob("T-01-*.md"))) == 1

    loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DOING))
    assert not list((base / "todo").glob("T-01-*.md"))
    assert loja.obter_tarefa(spec.id, "T-01").status is StatusTarefa.DOING


def test_tarefa_so_vai_para_done_com_commit(loja: FactoryStore) -> None:
    spec = _spec(loja)
    tarefa = Tarefa(id="T-01", spec=spec.id, titulo="Parser", status=StatusTarefa.DOING)
    loja.salvar_tarefa(tarefa)
    with pytest.raises(TransicaoInvalida):
        loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DONE))
    loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DONE, commit="abc123"))
    assert loja.obter_tarefa(spec.id, "T-01").commit == "abc123"


def test_adrs_sao_numerados_em_sequencia(loja: FactoryStore) -> None:
    assert loja.escrever_adr("Arquivos em vez de banco", "c", "d", "e").name.startswith("ADR-0001-")
    assert loja.escrever_adr("Outra", "c", "d", "e").name.startswith("ADR-0002-")


def test_nota_de_uma_spec_leva_o_id_da_spec_no_nome(loja: FactoryStore) -> None:
    nota = loja.escrever_nota("agy sem usage", "texto", spec="SPEC-001")
    assert "spec-001" in nota.name


def test_conhecimento_promovido_no_mesmo_tema_acumula_no_mesmo_arquivo(loja: FactoryStore) -> None:
    kb = loja.promover_conhecimento("Merge de pyproject", "manter a maior versão", "Sofia")
    outra = loja.promover_conhecimento("Merge de pyproject", "bumpar minor em feature", "Diego")
    assert outra == kb
    assert kb.read_text().count("- ") >= 2


def test_demanda_aceita_sai_da_entrada_e_vai_para_aceitas(loja: FactoryStore) -> None:
    d = loja.registrar_demanda(
        Demanda(arquivo="", titulo="Exportar trace", texto="em JSON", origem="terminal", criada_em=agora())
    )
    pendentes = loja.demandas_pendentes()
    assert [p.titulo for p in pendentes] == ["Exportar trace"]
    loja.aceitar_demanda(replace(d, spec="SPEC-001"))
    assert loja.demandas_pendentes() == []
    assert len(list((loja.raiz / "demandas" / "aceitas").glob("*.md"))) == 1


def test_commit_so_acontece_quando_algo_mudou(loja: FactoryStore) -> None:
    loja.salvar_persona(_persona())
    assert loja.commit("persona: Diego") is True
    assert loja.commit("nada mudou") is False


def test_registrar_a_mesma_fabrica_duas_vezes_guarda_uma(tmp_path: Path) -> None:
    assert registry.carregar().fabricas == ()
    registry.registrar_fabrica(tmp_path / "fab")
    registry.registrar_fabrica(tmp_path / "fab")
    assert registry.carregar().fabricas == ((tmp_path / "fab").resolve(),)


def test_gate_vale_pelo_factory_md_commitado_e_nao_pelo_editado_a_mao(loja: FactoryStore) -> None:
    """Uma persona com shell não troca o gate editando o FACTORY.md: `commit` só leva o arquivo quando ele
    foi gravado por `salvar_fabrica`, e a mudança à mão fica visível em `fabrica_alterada_fora`."""
    loja.salvar_fabrica(replace(loja.carregar_fabrica(), gates=Gate("true")))
    loja.commit("gate")
    fabrica_md = loja.raiz / "FACTORY.md"
    fabrica_md.write_text(fabrica_md.read_text().replace("comando: 'true'", "comando: 'false'"))
    assert "comando: 'false'" in fabrica_md.read_text()
    loja.commit("outra coisa")
    assert loja.carregar_fabrica_commitada().gates == Gate("true")
    assert loja.fabrica_alterada_fora()
