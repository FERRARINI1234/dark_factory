"""Adaptador do OpenCode (`opencode run --format json`): tradução dos streams gravados e configuração da sessão."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.providers.base import AdapterEvent
from dark_factory.providers.isolamento import Fronteira, Nivel
from dark_factory.providers.opencode import OpenCodeAdapter, traduzir
from tests.support.sessao import sessao_spec

STREAMS_GRAVADOS = Path(__file__).parent.parent / "fixtures" / "streams"


def _traduzir_gravado(nome: str) -> list[AdapterEvent]:
    eventos: list[AdapterEvent] = []
    custo = 0.0
    for linha in (STREAMS_GRAVADOS / nome).read_text().splitlines():
        novos, custo = traduzir(json.loads(linha), custo)
        eventos += novos
    return eventos


def test_turno_gravado_com_ferramenta_soma_o_custo_dos_passos_num_so_fim_de_turno() -> None:
    eventos = _traduzir_gravado("opencode_simple.jsonl")

    tipos = [e.tipo for e in eventos]
    assert tipos == ["sessao", "texto", "ferramenta", "uso", "sessao", "texto", "uso", "fim_turno"]
    fim = eventos[-1]
    assert fim.custo_usd is not None and abs(fim.custo_usd - (0.002297525 + 0.000231615)) < 1e-9
    assert fim.dados["sessao_id"] == eventos[0].dados["sessao_id"]
    assert eventos[2].dados == {"nome": "glob", "entrada": {"pattern": "*"}}
    assert eventos[3].contexto == 4 + 17829 and eventos[3].tokens_out == 137


def test_turno_retomado_continua_na_mesma_sessao_e_o_custo_recomeca() -> None:
    eventos = _traduzir_gravado("opencode_multiturn.jsonl")

    fins = [e for e in eventos if e.tipo == "fim_turno"]
    assert len(fins) == 2
    assert fins[0].dados["sessao_id"] == fins[1].dados["sessao_id"]
    assert fins[0].custo_usd is not None and fins[1].custo_usd is not None
    assert fins[0].custo_usd == pytest.approx(0.00026695 + 0.000247455)  # os dois passos do 1º turno
    assert fins[1].custo_usd == pytest.approx(0.00020171)  # o 2º turno recomeça do zero
    assert any("bloqueado" in str(e.dados.get("texto")) for e in eventos if e.tipo == "texto")


def test_erro_do_opencode_vira_evento_de_erro_com_a_mensagem() -> None:
    evento = {"type": "error", "error": {"name": "APIError", "data": {"message": "Update OpenCode"}}}
    eventos, _ = traduzir(evento, 0.0)
    assert [(e.tipo, e.dados) for e in eventos] == [("erro", {"mensagem": "Update OpenCode"})]


def test_retomada_usa_session_e_nunca_pede_permissao(tmp_path: Path) -> None:
    a = OpenCodeAdapter()
    a._sessao_id = "ses_1"
    args = a.argumentos(sessao_spec(tmp_path), "oi")
    assert args[-4:] == ["--session", "ses_1", "--", "oi"] and "--dangerously-skip-permissions" in args


def test_configuracao_da_sessao_traz_contexto_mcp_e_comandos_negados(tmp_path: Path) -> None:
    spec = sessao_spec(tmp_path, negar_comandos=("git push",))
    a = OpenCodeAdapter()
    a.preparar(spec)

    config = json.loads((spec.dir_runtime / "opencode.json").read_text())
    assert config["instructions"] == [str(spec.contexto_md)]
    assert config["mcp"]["dark-factory"] == {"type": "remote", "url": "http://127.0.0.1:1/mcp/tok", "enabled": True}
    assert config["permission"]["bash"] == {"*": "allow", "git push": "deny", "git push *": "deny"}
    assert "read" not in config["permission"]  # nível nenhum: só os comandos negados
    assert a.ambiente(spec) == {"OPENCODE_CONFIG": str(spec.dir_runtime / "opencode.json")}


def test_no_nivel_regras_nega_caminhos_relativos_a_raiz_e_o_que_fica_fora_dela(tmp_path: Path) -> None:
    fabrica = tmp_path / "fab"
    trabalho = fabrica / "worktrees" / "ana"
    trabalho.mkdir(parents=True)
    fronteira = Fronteira(Nivel.REGRAS, trabalho, tmp_path / "tmp", (fabrica / "specs", tmp_path / "home" / ".ssh"))

    permissoes = fronteira.permissoes_opencode((), fabrica)

    assert permissoes["read"]["specs"] == permissoes["read"]["specs/*"] == "deny"
    assert permissoes["read"][".env*"] == "deny" and permissoes["edit"] == permissoes["read"]
    assert not any(".ssh" in chave for chave in permissoes["read"])  # fora da raiz: external_directory
    assert permissoes["external_directory"] == "deny"


def test_configuracao_usa_a_raiz_do_git_acima_da_pasta_da_sessao(tmp_path: Path) -> None:
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    trabalho = tmp_path / "worktrees" / "ana"
    trabalho.mkdir(parents=True)
    spec = replace(
        sessao_spec(trabalho),
        fronteira=Fronteira(Nivel.REGRAS, trabalho, tmp_path / "tmp", (tmp_path / "specs",)),
    )
    config = OpenCodeAdapter().configuracao(spec)
    assert config["permission"]["read"]["specs/*"] == "deny"
