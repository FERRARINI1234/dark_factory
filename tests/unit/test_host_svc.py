"""Hosts de PR (GitHub, Azure DevOps, local): leitura de URLs e escolha do host pela fábrica."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Fabrica
from dark_factory.host_svc import escolher_host
from dark_factory.host_svc.azure_devops import partes_azure
from dark_factory.host_svc.base import HostErro, numero_do_pr
from dark_factory.host_svc.github import repo_github


@pytest.mark.parametrize("url", ["https://github.com/acme/app.git", "git@github.com:acme/app"])
def test_repo_github_extrai_dono_e_nome_de_https_e_ssh(url: str) -> None:
    assert repo_github(url) == "acme/app"


@pytest.mark.parametrize(
    "url", ["https://dev.azure.com/org/Proj/_git/repo", "https://org.visualstudio.com/Proj/_git/repo.git"]
)
def test_partes_azure_extrai_organizacao_projeto_e_repo_dos_dois_formatos(url: str) -> None:
    assert partes_azure(url) == ("org", "Proj", "repo")


def test_numero_do_pr_vem_do_fim_da_url() -> None:
    assert numero_do_pr("https://github.com/acme/app/pull/42") == "42"


def test_numero_do_pr_sem_numero_e_erro() -> None:
    with pytest.raises(HostErro):
        numero_do_pr("sem número")


@pytest.mark.parametrize(
    ("url", "host", "esperado"),
    [
        ("https://github.com/acme/app", "auto", "github"),
        ("https://dev.azure.com/o/p/_git/r", "auto", "azure_devops"),
        ("/srv/repos/app.git", "auto", "local"),
        ("https://github.com/acme/app", "local", "local"),
    ],
)
def test_escolher_host_pela_url_ou_pelo_host_forcado(tmp_path: Path, url: str, host: str, esperado: str) -> None:
    fabrica = replace(Fabrica(raiz=tmp_path, nome="t", repo_alvo=url), host=host)
    assert escolher_host(fabrica).nome == esperado
