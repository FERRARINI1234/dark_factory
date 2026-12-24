"""CLI `dark-factory` de ponta a ponta pelo Typer, contra fábricas reais em `tmp_path`.

O fixture `home` (autouse) isola DARK_FACTORY_HOME, então `init` e `factory new` nunca tocam a máquina.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from dark_factory.cli import app
from dark_factory.providers.base import VARIAVEL_PERSONA
from dark_factory.store.factory_store import FactoryStore


def _cli(*args: str) -> Result:
    return CliRunner().invoke(app, list(args))


def _ok(*args: str) -> str:
    """Roda o comando, exige código 0 e devolve a saída."""
    r = _cli(*args)
    assert r.exit_code == 0, r.output
    return r.output


def _nova_fabrica(pasta: Path, nome: str, repo: Path, *extra: str) -> str:
    return _ok("factory", "new", str(pasta), "--nome", nome, "--repo", str(repo), *extra)


@pytest.fixture
def sem_clis_da_maquina(monkeypatch: pytest.MonkeyPatch) -> None:
    """`doctor` não acha claude, cursor nem gh: o resultado não depende do que está instalado."""
    monkeypatch.setattr("dark_factory.cli.shutil.which", lambda _: None)


@pytest.fixture
def alfa(tmp_path: Path, repo_remoto: Path, sem_clis_da_maquina: None) -> FactoryStore:
    """`init` seguido de `factory new` da fábrica "Alfa", que vira a fábrica padrão dos comandos."""
    _ok("init")
    _nova_fabrica(tmp_path / "fab", "Alfa", repo_remoto)
    return FactoryStore((tmp_path / "fab").resolve())


def test_init_grava_o_token_de_admin_legivel_so_pelo_dono(home: Path) -> None:
    _ok("init")
    assert (home / "admin.token").stat().st_mode & 0o777 == 0o600


def test_factory_new_clona_o_repo_alvo_e_registra_a_fabrica(tmp_path: Path, repo_remoto: Path) -> None:
    saida = _nova_fabrica(tmp_path / "fab", "Alfa", repo_remoto)
    assert "criada" in saida and (tmp_path / "fab" / "repo" / "HEAD").exists()
    assert "Alfa" in _ok("factory", "list")


def test_fabrica_nova_ja_tem_supervisor_e_revisor(alfa: FactoryStore) -> None:
    personas = _ok("persona", "list")
    assert "Supervisor" in personas and "Revisor" in personas


def test_persona_new_e_edit_gravam_chefe_skills_e_janela_de_contexto(alfa: FactoryStore) -> None:
    _ok(
        "persona",
        "new",
        "Diego",
        "--funcao",
        "Engenheiro de Dados",
        "--agente",
        "supervisor",
        "--chefe",
        "Supervisor",
        "--skill",
        "python",
        "--mcp",
        "context7",
    )
    _ok("persona", "edit", "Diego", "--contexto", "80000")
    diego = next(p for p in alfa.listar_personas() if p.nome == "Diego")
    assert diego.janela_contexto_max == 80000 and diego.skills == ("python",)


def test_persona_desativada_aparece_como_inativa(alfa: FactoryStore) -> None:
    _ok("persona", "new", "Diego", "--funcao", "Dev", "--agente", "supervisor")
    _ok("persona", "disable", "Diego")
    assert "INATIVA" in _ok("persona", "list")


def test_persona_com_agente_inexistente_falha(alfa: FactoryStore) -> None:
    assert _cli("persona", "new", "X", "--funcao", "Y", "--agente", "nao-existe").exit_code == 1


def test_agente_list_e_show_mostram_os_agentes_da_fabrica(alfa: FactoryStore) -> None:
    assert "supervisor" in _ok("agente", "list")
    assert "# Supervisor" in _ok("agente", "show", "supervisor")


def test_demanda_pela_cli_fica_pendente_com_origem_cli(alfa: FactoryStore) -> None:
    assert "registrada" in _ok("demanda", "Exportar trace", "--texto", "em JSON")
    assert alfa.demandas_pendentes()[0].origem == "cli"


def test_admin_token_mostra_a_configuracao_do_mcp_de_admin(alfa: FactoryStore) -> None:
    assert "dark-factory-admin" in _ok("admin-token")


def test_doctor_diz_ok_para_fabrica_com_clone_supervisor_e_revisor(alfa: FactoryStore) -> None:
    assert "Alfa: ok" in _cli("doctor").output


def test_doctor_avisa_fabrica_sem_gate(alfa: FactoryStore) -> None:
    saida = _cli("doctor").output
    assert "Alfa: sem gate" in saida and "não commitada" not in saida


def test_doctor_avisa_factory_md_editado_sem_commit(alfa: FactoryStore) -> None:
    with (alfa.raiz / "FACTORY.md").open("a") as f:
        f.write("\nmudança à mão\n")
    assert "Alfa: FACTORY.md tem mudança não commitada" in _cli("doctor").output


def test_doctor_nao_avisa_gate_de_fabrica_criada_com_gate(
    tmp_path: Path, repo_remoto: Path, sem_clis_da_maquina: None
) -> None:
    _nova_fabrica(tmp_path / "beta", "Beta", repo_remoto, "--gate", "uv run pytest -q")
    assert "Beta: sem gate" not in _cli("doctor").output


@pytest.mark.parametrize("comando", [["serve"], ["init"], ["factory", "new", "x", "--nome", "a", "--repo", "b"]])
def test_dentro_de_uma_persona_a_cli_recusa_subir_ou_criar_fabrica(
    comando: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uma persona com shell não pode subir outra fábrica nem mexer no registro do dono."""
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    r = _cli(*comando)
    assert r.exit_code == 2 and "dentro da sessão de uma persona" in r.output


def test_dentro_de_uma_persona_a_cli_ainda_lista_fabricas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VARIAVEL_PERSONA, "u1")
    assert _cli("factory", "list").exit_code == 0


def test_cerebro_buscar_ver_e_caminho_pelo_terminal(alfa: FactoryStore) -> None:
    from tests.support.cerebro import nota

    nota(alfa.raiz, "negocio/entidades/pedido", "# Pedido", tipo="entidade", descricao="Uma venda.")
    nota(
        alfa.raiz,
        "negocio/regras/frete",
        "# Frete\n\n## Relações\n- aplica_se_a [[pedido]]",
        tipo="regra",
        descricao="Frete grátis acima de 300.",
    )
    assert "negocio/regras/frete" in _ok("cerebro", "buscar", "frete grátis")
    assert "`negocio/regras/frete` aplica_se_a →" in _ok("cerebro", "ver", "pedido")
    assert "aplica_se_a" in _ok("cerebro", "caminho", "frete", "pedido")
    r = _cli("cerebro", "ver", "fantasma")
    assert r.exit_code == 1 and "não existe" in r.output


def test_cerebro_lint_sai_com_erro_quando_ha_link_quebrado(alfa: FactoryStore) -> None:
    from tests.support.cerebro import nota

    _ok("cerebro", "lint")
    nota(alfa.raiz, "padroes/nomes", "# Nomes\n\n## Relações\n- usa [[inexistente]]", tipo="padrao", descricao="d")
    r = _cli("cerebro", "lint")
    assert r.exit_code == 1 and "link quebrado usa [[inexistente]]" in r.output
