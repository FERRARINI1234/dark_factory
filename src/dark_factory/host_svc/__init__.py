from __future__ import annotations

from dark_factory.domain.models import Fabrica
from dark_factory.host_svc.azure_devops import AzureDevOpsHost
from dark_factory.host_svc.base import HostPR
from dark_factory.host_svc.github import GitHubHost
from dark_factory.host_svc.local import LocalHost


def escolher_host(fabrica: Fabrica) -> HostPR:
    """Strategy pelo campo host do FACTORY.md, ou pela URL do repositório alvo quando host = auto."""
    url = fabrica.repo_alvo
    tipo = fabrica.host
    if tipo == "auto":
        tipo = (
            "github"
            if "github.com" in url
            else "azure_devops"
            if ("dev.azure.com" in url or "visualstudio.com" in url)
            else "local"
        )
    repo = fabrica.raiz / "repo"
    if tipo == "github":
        return GitHubHost(url, repo)
    if tipo == "azure_devops":
        return AzureDevOpsHost(url, repo)
    return LocalHost(repo, fabrica.raiz / ".runtime")
