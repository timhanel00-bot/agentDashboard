"""Forges the host reads CI from (``anet repo ci``) and writes changes to:
one interface, one module per forge.

``forge_for(host)`` picks the implementation: ``github.com`` (or a host listed in
``AGENT_DASHBOARD_GITHUB_HOSTS``) is GitHub, every other host GitLab. Add a forge by writing a
``Forge`` subclass and listing it in ``_KINDS``.
"""

from __future__ import annotations

import os

from agent_dashboard.repos.forges.base import CiError, Forge
from agent_dashboard.repos.forges.github import GitHub
from agent_dashboard.repos.forges.gitlab import GitLab

_KINDS: dict[str, type[Forge]] = {"github": GitHub, "gitlab": GitLab}


def kind_of(host: str) -> str:
    github = {"github.com"} | {
        h.strip().lower()
        for h in os.environ.get("AGENT_DASHBOARD_GITHUB_HOSTS", "").split(",")
        if h.strip()
    }
    return "github" if host.lower() in github else "gitlab"


def forge_for(host: str, account: str | None = None, token_id: str | None = None) -> Forge:
    """``account``: the login to act as; another one is refused (``Forge.account_in_use``).
    ``token_id``: the dashboard token to use, else the host's default (``tokens``)."""
    return _KINDS[kind_of(host)](host, account, token_id)


__all__ = ["CiError", "Forge", "forge_for", "kind_of"]
