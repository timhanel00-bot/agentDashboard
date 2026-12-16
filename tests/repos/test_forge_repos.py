"""repos.create, repos.archive, repos.delete: agents ask, the user approves, the host sends."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.repos import forgerepos
from agent_dashboard.repos.forges import CiError
from agent_dashboard.repos.forges.github import GitHub
from agent_dashboard.repos.forges.gitlab import GitLab
from agent_dashboard.testing import add_agent


class FakeForge:
    kind = "github"

    def __init__(self):
        self.repos = {"me/old": {"path": "me/old", "archived": False, "private": True, "url": "u"}}
        self.calls = []

    def account_in_use(self, own):
        return "me"

    def read_repo(self, path):
        return self.repos.get(path)

    def create_repo(self, path, private, description, login):
        self.calls.append(("create", path, private, description, login))
        self.repos[path] = {"path": path, "archived": False, "private": private, "url": "new"}
        return "https://github.com/" + path

    def archive_repo(self, path, archived):
        self.calls.append(("archive", path, archived))
        self.repos[path]["archived"] = archived
        return "https://github.com/" + path

    def delete_repo(self, path):
        self.calls.append(("delete", path))
        del self.repos[path]


@pytest.fixture
def forge(monkeypatch):
    fake = FakeForge()
    monkeypatch.setattr(forgerepos, "forge_for", lambda host, account=None: fake)
    return fake


def agent_with(services, *options):
    return add_agent(services, "keeper", capabilities=["repos.manage", *options])


async def ask(services, agent, operation, **args):
    return await services.get("control").handle(agent.id, operation, args)


def items(services):
    return [i for i in services.get("attention").list(open_only=True) if i.kind == "forge"]


async def test_create_waits_for_the_user_and_is_sent_on_approval(services, forge):
    agent = agent_with(services, "repos.create")
    answer = await ask(
        services, agent, "repos.forge_create", path="me/new", description="A tool", reason="r"
    )
    assert answer["status"] == "waiting for the user" and not forge.calls
    [item] = items(services)
    assert "create the private repository me/new on github.com" in item.summary
    assert "as me" in item.summary and "A tool" in item.summary
    done = await services.get("repos").forge_repos.approve(answer["request"])
    assert done.status == "done" and done.url == "https://github.com/me/new"
    assert forge.calls == [("create", "me/new", True, "A tool", "me")]
    assert not items(services)
    notes = [m.body for m in services.get("messaging").messages() if agent.id in m.recipients]
    assert any("approved by the user" in n and "done" in n for n in notes)


async def test_archive_delete_and_reject(services, forge):
    agent = agent_with(services, "repos.archive", "repos.delete")
    fr = services.get("repos").forge_repos
    archive = await ask(services, agent, "repos.forge_archive", path="me/old")
    delete = await ask(services, agent, "repos.forge_delete", path="me/old")
    assert any("DELETE me/old on github.com for good" in i.summary for i in items(services))
    assert (await fr.approve(archive["request"])).status == "done"
    assert forge.repos["me/old"]["archived"]
    with pytest.raises(ControlError, match="already archived"):
        await ask(services, agent, "repos.forge_archive", path="me/old")
    assert (await fr.reject(delete["request"])).status == "rejected"
    assert "me/old" in forge.repos
    undo = await ask(services, agent, "repos.forge_archive", path="me/old", undo=True)
    assert (await fr.approve(undo["request"])).status == "done"
    assert not forge.repos["me/old"]["archived"]


async def test_the_state_is_read_again_on_approval(services, forge):
    agent = agent_with(services, "repos.create", "repos.delete")
    fr = services.get("repos").forge_repos
    create = await ask(services, agent, "repos.forge_create", path="me/new")
    delete = await ask(services, agent, "repos.forge_delete", path="me/old")
    forge.repos["me/new"] = {"path": "me/new", "archived": False, "private": True, "url": ""}
    del forge.repos["me/old"]
    assert "already exists" in (await fr.approve(create["request"])).error
    assert "no repository" in (await fr.approve(delete["request"])).error
    assert forge.calls == []


async def test_each_action_is_its_own_option_and_paths_are_checked(services, forge):
    agent = agent_with(services)
    for operation in ("repos.forge_create", "repos.forge_archive", "repos.forge_delete"):
        with pytest.raises(ControlDenied, match="switched off for you"):
            await ask(services, agent, operation, path="me/old")
    agent = agent_with(services, "repos.create")
    for path in ("me", "../x/y", "a/b/c", "me/ new"):
        with pytest.raises(ControlError, match="owner/name"):
            await ask(services, agent, "repos.forge_create", path=path)
    with pytest.raises(ControlError, match="already exists"):
        await ask(services, agent, "repos.forge_create", path="me/old.git")


class Recorder:
    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def get(self, path, params=None, raw=False):
        if path not in self.answers:
            raise CiError("HTTP 404", 404)
        return self.answers[path], {}

    def send(self, method, path, body):
        self.sent.append((method, path, body))
        return {"html_url": "h", "web_url": "w"}


def test_github_and_gitlab_requests(monkeypatch):
    gh = GitHub("github.com")
    monkeypatch.setattr(GitHub, "http", Recorder({}), raising=False)
    assert gh.read_repo("me/x") is None
    gh.create_repo("me/x", True, "d", "me")
    gh.create_repo("org/x", False, "", "me")
    gh.archive_repo("me/x", True)
    gh.delete_repo("me/x")
    assert [s[:2] for s in gh.http.sent] == [
        ("POST", "user/repos"),
        ("POST", "orgs/org/repos"),
        ("PATCH", "repos/me/x"),
        ("DELETE", "repos/me/x"),
    ]
    gl = GitLab("gitlab.example")
    monkeypatch.setattr(
        GitLab, "http", Recorder({"namespaces/grp%2Fsub": {"id": 9}}), raising=False
    )
    gl.create_repo("grp/sub/x", True, "", "me")
    gl.archive_repo("grp/sub/x", False)
    gl.delete_repo("grp/sub/x")
    assert gl.http.sent[0][2]["namespace_id"] == 9 and gl.http.sent[0][2]["visibility"] == "private"
    assert [s[:2] for s in gl.http.sent[1:]] == [
        ("POST", "projects/grp%2Fsub%2Fx/unarchive"),
        ("DELETE", "projects/grp%2Fsub%2Fx"),
    ]
