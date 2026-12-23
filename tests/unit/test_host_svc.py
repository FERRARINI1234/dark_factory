from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dark_factory.domain.models import Fabrica
from dark_factory.host_svc import escolher_host
from dark_factory.host_svc.azure_devops import partes_azure
from dark_factory.host_svc.base import HostErro, numero_do_pr
from dark_factory.host_svc.github import repo_github


def test_parse_urls() -> None:
    assert repo_github("https://github.com/acme/app.git") == "acme/app"
    assert repo_github("git@github.com:acme/app") == "acme/app"
    assert partes_azure("https://dev.azure.com/org/Proj/_git/repo") == ("org", "Proj", "repo")
    assert partes_azure("https://org.visualstudio.com/Proj/_git/repo.git") == ("org", "Proj", "repo")
    assert numero_do_pr("https://github.com/acme/app/pull/42") == "42"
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
def test_escolher_host(tmp_path: Path, url: str, host: str, esperado: str) -> None:
    fabrica = replace(Fabrica(raiz=tmp_path, nome="t", repo_alvo=url), host=host)
    assert escolher_host(fabrica).nome == esperado
