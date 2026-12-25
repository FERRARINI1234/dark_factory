from __future__ import annotations

from dark_factory.domain.models import Factory
from dark_factory.host_svc.azure_devops import AzureDevOpsHost
from dark_factory.host_svc.base import HostPR
from dark_factory.host_svc.github import GitHubHost
from dark_factory.host_svc.local import LocalHost


def choose_host(factory: Factory) -> HostPR:
    """Strategy chosen by the host field of FACTORY.md, or by the target repository URL when host = auto."""
    url = factory.target_repo
    kind = factory.host
    if kind == "auto":
        kind = (
            "github"
            if "github.com" in url
            else "azure_devops"
            if ("dev.azure.com" in url or "visualstudio.com" in url)
            else "local"
        )
    repo = factory.root / "repo"
    if kind == "github":
        return GitHubHost(url, repo)
    if kind == "azure_devops":
        return AzureDevOpsHost(url, repo)
    return LocalHost(repo, factory.root / ".runtime")
