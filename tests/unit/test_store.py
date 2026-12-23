from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import (
    Demanda,
    Fabrica,
    Gate,
    Persona,
    Provedor,
    Spec,
    StatusSpec,
    StatusTarefa,
    Tarefa,
)
from dark_factory.domain.states import TransicaoInvalida
from dark_factory.store import registry
from dark_factory.store.factory_store import FactoryStore, NaoEncontrado, agora


@pytest.fixture
def loja(tmp_path: Path) -> FactoryStore:
    return FactoryStore.criar(Fabrica(raiz=tmp_path / "fab", nome="Teste", repo_alvo="/tmp/alvo.git"))


def _persona(**kw: object) -> Persona:
    base = Persona(
        uuid="7f3c9a1e-0000-0000-0000-000000000001",
        nome="Diego",
        funcao="Engenheiro de Dados",
        provedor=Provedor.CLAUDE,
        modelo="claude-haiku-5-5",
        agente_base="python-developer",
        skills=("python",),
        quem_sou="Direto.",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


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


def test_criar_fabrica_gera_estrutura_e_git(loja: FactoryStore) -> None:
    raiz = loja.raiz
    assert (raiz / ".git").is_dir()
    assert (raiz / ".gitignore").read_text() == "repo/\nworktrees/\n.runtime/\n"
    for pasta in ("personas", "specs", "adr", "notes", "knowledgebase", "demandas/entrada", "agentes"):
        assert (raiz / pasta).is_dir()
    assert loja.carregar_fabrica().nome == "Teste"


def test_persona_roundtrip_e_tres_arquivos(loja: FactoryStore) -> None:
    pasta = loja.salvar_persona(_persona())
    assert pasta.name == "7f3c9a1e-0000-0000-0000-000000000001-diego"
    assert {p.name for p in pasta.iterdir()} == {"PERSONA.md", "MEMORIA.md", "TAREFAS.md"}
    lida = loja.obter_persona(_persona().uuid)
    assert lida == _persona()


def test_editar_persona_mantem_memoria(loja: FactoryStore) -> None:
    loja.salvar_persona(_persona())
    loja.acrescentar_memoria(_persona().uuid, "O repo usa uv.")
    loja.salvar_persona(_persona(modelo="claude-sonnet-5-6"))
    assert loja.obter_persona(_persona().uuid).modelo == "claude-sonnet-5-6"
    assert "O repo usa uv." in loja.ler_memoria(_persona().uuid)


def test_persona_inexistente(loja: FactoryStore) -> None:
    with pytest.raises(NaoEncontrado):
        loja.obter_persona("nao-existe")


def test_ids_sequenciais(loja: FactoryStore) -> None:
    assert _spec(loja).id == "SPEC-001"
    assert _spec(loja).id == "SPEC-002"


def test_status_da_tarefa_e_a_pasta(loja: FactoryStore) -> None:
    spec = _spec(loja)
    tarefa = Tarefa(id=loja.proximo_id_tarefa(spec.id), spec=spec.id, titulo="Parser", status=StatusTarefa.TODO)
    loja.salvar_tarefa(tarefa)
    base = loja.raiz / "specs" / spec.pasta / "tarefas"
    assert len(list((base / "todo").glob("T-01-*.md"))) == 1

    loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DOING))
    assert not list((base / "todo").glob("T-01-*.md"))
    assert loja.obter_tarefa(spec.id, "T-01").status is StatusTarefa.DOING


def test_mover_para_done_sem_commit_e_recusado(loja: FactoryStore) -> None:
    spec = _spec(loja)
    tarefa = Tarefa(id="T-01", spec=spec.id, titulo="Parser", status=StatusTarefa.DOING)
    loja.salvar_tarefa(tarefa)
    with pytest.raises(TransicaoInvalida):
        loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DONE))
    loja.salvar_tarefa(replace(tarefa, status=StatusTarefa.DONE, commit="abc123"))
    assert loja.obter_tarefa(spec.id, "T-01").commit == "abc123"


def test_conhecimento(loja: FactoryStore) -> None:
    assert loja.escrever_adr("Arquivos em vez de banco", "c", "d", "e").name.startswith("ADR-0001-")
    assert loja.escrever_adr("Outra", "c", "d", "e").name.startswith("ADR-0002-")
    nota = loja.escrever_nota("agy sem usage", "texto", spec="SPEC-001")
    assert "spec-001" in nota.name
    kb = loja.promover_conhecimento("Merge de pyproject", "manter a maior versão", "Sofia")
    loja.promover_conhecimento("Merge de pyproject", "bumpar minor em feature", "Diego")
    assert kb.read_text().count("- ") >= 2


def test_demandas_entrada_e_aceite(loja: FactoryStore) -> None:
    d = loja.registrar_demanda(
        Demanda(arquivo="", titulo="Exportar trace", texto="em JSON", origem="terminal", criada_em=agora())
    )
    pendentes = loja.demandas_pendentes()
    assert [p.titulo for p in pendentes] == ["Exportar trace"]
    loja.aceitar_demanda(replace(d, spec="SPEC-001"))
    assert loja.demandas_pendentes() == []
    assert len(list((loja.raiz / "demandas" / "aceitas").glob("*.md"))) == 1


def test_commit_no_git_da_fabrica(loja: FactoryStore) -> None:
    loja.salvar_persona(_persona())
    assert loja.commit("persona: Diego") is True
    assert loja.commit("nada mudou") is False


def test_registry(tmp_path: Path) -> None:
    assert registry.carregar().fabricas == ()
    registry.registrar_fabrica(tmp_path / "fab")
    registry.registrar_fabrica(tmp_path / "fab")
    assert registry.carregar().fabricas == ((tmp_path / "fab").resolve(),)


def test_gate_vem_do_factory_md_commitado(loja: FactoryStore) -> None:
    loja.salvar_fabrica(replace(loja.carregar_fabrica(), gates=Gate("true")))
    loja.commit("gate")
    fabrica_md = loja.raiz / "FACTORY.md"
    fabrica_md.write_text(fabrica_md.read_text().replace("comando: 'true'", "comando: 'false'"))
    assert "comando: 'false'" in fabrica_md.read_text()
    loja.commit("outra coisa")
    assert loja.carregar_fabrica_commitada().gates == Gate("true")
    assert loja.fabrica_alterada_fora()
