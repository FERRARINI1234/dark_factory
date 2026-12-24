"""Métricas por persona, modelo e provedor, a partir do fluxo real (uma devolução e uma aprovação)."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import pytest
from typer.testing import CliRunner

from dark_factory.admin.fabricas import token_admin
from dark_factory.admin.mcp_admin import criar_mcp_admin
from dark_factory.api.app import com_mcp, criar_app
from dark_factory.cli import app
from dark_factory.mcp_server.server import criar_servidor_mcp
from dark_factory.telemetry.index import Telemetria
from dark_factory.telemetry.linha_do_tempo import LinhaDoTempo
from dark_factory.telemetry.metricas import Metricas, intervalo, relatorio
from tests.support.bancada import Bancada
from tests.support.equipe import DIEGO, SOFIA
from tests.support.git import commitar
from tests.support.orquestracao import MontarCena, eco
from tests.support.servidor import chamar_ferramenta, servidor_no_ar


def _por(chave: str, linhas: list[dict[str, object]]) -> dict[str, object]:
    return next(x for x in linhas if x["chave"] == chave)


async def test_devolucao_e_aprovacao_dao_os_numeros_exatos(bancada: Bancada) -> None:
    b = bancada
    b.f.eventos.ouvir(LinhaDoTempo(b.store.runtime).gravar)
    telemetria = Telemetria.carregar(b.store.runtime)
    s = b.spec("Parser")
    t = b.tarefa(s, "Ler YAML")
    commitar(await b.iniciar(s, t), "ler.py", "ler = 1\n")
    telemetria.registrar_span(
        {
            "persona": DIEGO,
            "modelo": "claude-haiku-5-5",
            "provedor": "claude",
            "spec": s,
            "tarefa": t,
            "tokens_in": 1000,
            "tokens_out": 200,
            "custo_usd": 0.03,
            "duracao_s": 120.0,
        }
    )
    await b.f.reportar_conclusao(b.diego, s, t, "feito")
    b.f.devolver_tarefa(b.sofia, s, t, "faltou teste")
    await b.f.reportar_conclusao(b.diego, s, t, "agora com teste")
    telemetria.registrar_span(
        {
            "persona": DIEGO,
            "modelo": "claude-haiku-5-5",
            "provedor": "claude",
            "spec": s,
            "tarefa": t,
            "tokens_in": 500,
            "tokens_out": 100,
            "custo_usd": 0.01,
            "duracao_s": 60.0,
        }
    )
    telemetria.registrar_span(
        {
            "persona": SOFIA,
            "modelo": "claude-opus-5-5",
            "provedor": "claude",
            "tokens_in": 300,
            "tokens_out": 50,
            "custo_usd": 0.05,
            "duracao_s": 30.0,
        }
    )
    await b.f.integrar_tarefa(b.sofia, s, t)

    m = Metricas(b.store.runtime, b.store.listar_personas()).calcular()

    diego = _por("Diego", m["persona"])
    assert (diego["concluidas"], diego["devolucoes"], diego["decisoes"]) == (1, 1, 0)
    assert diego["custo_usd"] == pytest.approx(0.04) and diego["custo_por_tarefa"] == pytest.approx(0.04)
    assert diego["minutos_por_tarefa"] == pytest.approx(3.0) and diego["tokens"] == 1800
    sofia = _por("Sofia", m["persona"])
    assert (sofia["decisoes"], sofia["aprovacoes"], sofia["taxa_aprovacao"]) == (2, 1, 0.5)
    assert sofia["concluidas"] == 0 and sofia["custo_por_tarefa"] is None
    haiku = _por("claude-haiku-5-5", m["modelo"])
    assert (haiku["concluidas"], haiku["devolucoes"], haiku["custo_usd"]) == (1, 1, pytest.approx(0.04))
    assert _por("claude-opus-5-5", m["modelo"])["custo_usd"] == pytest.approx(0.05)
    claude = _por("claude", m["provedor"])
    assert claude["custo_usd"] == pytest.approx(0.09) and claude["concluidas"] == 1

    texto = relatorio(m)
    assert "## Por persona" in texto and "## Por modelo" in texto and "1/2" in texto

    futuro = datetime.now().astimezone() + timedelta(hours=1)
    vazio = Metricas(b.store.runtime, b.store.listar_personas()).calcular(desde=futuro)
    assert all(not linhas for linhas in vazio.values())


def test_intervalo_aceita_dias_horas_e_minutos() -> None:
    agora = datetime(2026, 12, 24, 12, 0).astimezone()
    assert intervalo("7d", agora) == agora - timedelta(days=7)
    assert intervalo("24h", agora) == agora - timedelta(hours=24)
    assert intervalo(None) is None
    with pytest.raises(ValueError, match="intervalo inválido"):
        intervalo("7x")


def _span_do_diego(b: Bancada) -> None:
    Telemetria.carregar(b.store.runtime).registrar_span(
        {
            "persona": DIEGO,
            "modelo": "claude-haiku-5-5",
            "provedor": "claude",
            "tokens_in": 10,
            "tokens_out": 5,
            "custo_usd": 0.02,
            "duracao_s": 3.0,
        }
    )


async def test_metricas_pela_api(bancada: Bancada, montar_cena: MontarCena) -> None:
    _span_do_diego(bancada)
    orq = montar_cena(bancada.store, padrao=eco).orq
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        r = await c.get("/api/metricas", params={"desde": "7d"})
        assert r.status_code == 200 and _por("Diego", r.json()["persona"])["custo_usd"] == pytest.approx(0.02)
        assert (await c.get("/api/metricas", params={"desde": "ontem"})).status_code == 422


async def test_metricas_pelo_mcp_admin(bancada: Bancada, montar_cena: MontarCena) -> None:
    _span_do_diego(bancada)
    orq = montar_cena(bancada.store, padrao=eco).orq
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_metricas", desde="24h")
    assert not erro and "## Por modelo" in texto and "claude-haiku-5-5" in texto


def test_metricas_pela_cli(bancada: Bancada) -> None:
    _span_do_diego(bancada)
    r = CliRunner().invoke(app, ["metricas", "-f", str(bancada.store.raiz), "--desde", "7d"])
    assert r.exit_code == 0 and "Diego" in r.output and "0.0200" in r.output
    assert CliRunner().invoke(app, ["metricas", "-f", str(bancada.store.raiz), "--desde", "x"]).exit_code == 2


async def _spec_com_devolucao(b: Bancada) -> str:
    b.f.eventos.ouvir(LinhaDoTempo(b.store.runtime).gravar)
    s = b.spec("Linha")
    t = b.tarefa(s, "A")
    commitar(await b.iniciar(s, t), "a.py", "a = 1\n")
    Telemetria.carregar(b.store.runtime).registrar_span({"persona": DIEGO, "spec": s, "tarefa": t, "custo_usd": 0.5})
    await b.f.reportar_conclusao(b.diego, s, t, "feito")
    b.f.devolver_tarefa(b.sofia, s, t, "faltou teste")
    return s


async def test_linha_do_tempo_na_api(bancada: Bancada, montar_cena: MontarCena) -> None:
    s = await _spec_com_devolucao(bancada)
    orq = montar_cena(bancada.store, padrao=eco).orq
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=criar_app(orq)), base_url="http://t") as c:
        eventos = (await c.get(f"/api/specs/{s.lower()}/linha-do-tempo")).json()
        assert [e.get("acao") for e in eventos if e["tipo"] == "tarefa"] == [
            "criada",
            "iniciada",
            "concluida",
            "devolvida",
        ]
        assert eventos[-1]["custo_acumulado_usd"] == pytest.approx(0.5)
        assert (await c.get("/api/specs/SPEC-404/linha-do-tempo")).status_code == 404


async def test_linha_do_tempo_no_mcp_admin(bancada: Bancada, montar_cena: MontarCena) -> None:
    s = await _spec_com_devolucao(bancada)
    orq = montar_cena(bancada.store, padrao=eco).orq
    asgi = com_mcp(orq, criar_servidor_mcp(orq.ferramentas, orq.tokens), criar_mcp_admin(orq, token_admin()))
    async with servidor_no_ar(asgi) as raiz:
        erro, texto = await chamar_ferramenta(f"{raiz}/admin/{token_admin()}", "admin_ver_spec", spec_id=s)
    assert not erro and "Linha do tempo" in texto and "devolvida por Sofia: faltou teste" in texto


async def test_linha_do_tempo_na_cli(bancada: Bancada) -> None:
    s = await _spec_com_devolucao(bancada)
    r = CliRunner().invoke(app, ["status", "-f", str(bancada.store.raiz), "--spec", s, "--linha"])
    assert r.exit_code == 0 and "US$ 0.5000" in r.output and "T-01 devolvida" in r.output
