"""repos.configure: agents edit the project's repo entries as the Repos view does."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.testing import add_agent


@pytest.fixture
def repos(services, monkeypatch):
    service = services.get("repos")
    monkeypatch.setattr(service, "spawn", lambda coro: coro.close())  # no clone, no network
    return service


async def run(services, agent, operation, **args):
    return await services.get("control").handle(agent.id, operation, args)


async def test_configure_adds_edits_and_removes_entries(services, repos):
    agent = add_agent(services, "keeper", capabilities=["repos.manage", "repos.configure"])
    added = await run(services, agent, "repos.add", url="https://github.com/me/lib.git")
    assert added["repo"] == "lib" and added["status"] == "cloning"
    [repo] = repos.list(services.projects.default_id())
    assert repo.level is None  # top level of the project

    changed = await run(
        services, agent, "repos.set", repo="lib", change_project="up/lib", forge_account="me"
    )
    assert changed["change_project"] == "up/lib" and changed["forge_account"] == "me"
    cleared = await run(services, agent, "repos.set", repo="lib", change_project="")
    assert cleared["change_project"] is None and cleared["forge_account"] == "me"
    with pytest.raises(ControlError, match="at least one field"):
        await run(services, agent, "repos.set", repo="lib")

    assert (await run(services, agent, "repos.remove", repo="lib")) == {"removed": "lib"}
    assert repos.list(services.projects.default_id()) == []


async def test_agents_add_forge_urls_only(services, repos):
    agent = add_agent(services, "keeper", capabilities=["repos.manage", "repos.configure"])
    for url in ("/home/user/secret", "file:///etc", "./here"):
        with pytest.raises(ControlDenied, match="forge URL"):
            await run(services, agent, "repos.add", url=url)
    added = await run(services, agent, "repos.add", url="git@gitlab.com:me/tool.git")
    assert added["repo"] == "tool"


async def test_configure_is_an_option_of_repos_manage(services, repos):
    agent = add_agent(services, "reader", capabilities=["repos.manage"])
    with pytest.raises(ControlDenied, match="switched off for you"):
        await run(services, agent, "repos.add", url="https://github.com/me/lib.git")
    assert repos.list(services.projects.default_id()) == []
