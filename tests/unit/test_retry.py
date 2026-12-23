"""Política de retomada quando o provedor cai: atrasos crescentes e um limite de tentativas."""

from __future__ import annotations

from dark_factory.orchestrator.retry import PoliticaDeRetry


def test_atraso_por_tentativa_segue_a_tabela_e_acaba_depois_da_ultima() -> None:
    politica = PoliticaDeRetry((10, 60, 300))
    assert [politica.proximo(n) for n in (0, 1, 2, 3, 4)] == [None, 10, 60, 300, None]
