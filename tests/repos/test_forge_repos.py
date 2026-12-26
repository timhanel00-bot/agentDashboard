"""repos.create, repos.archive, repos.delete: agents ask, the user approves, the host sends."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.repos import forgerepos
from agent_dashboard.repos.forges import CiError, forge_for, tokens
from agent_dashboard.repos.forges.github import GitHub
from agent_dashboard.repos.forges.gitlab import GitLab
from agent_dashboard.repos.git import GitError
from agent_dashboard.repos.models import Repo
from agent_dashboard.testing import add_agent


class FakeForge:
    kind = "github"

    def __init__(self):
        self.repos = {"me/old": {"path": "me/old", "archived": False, "private": True, "url": "u"}}
        self.calls = []

    def account_token(self):
        return None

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


@pytest.fixture
def accounts(services, monkeypatch, tmp_path):
    """github.com with two stored accounts, ``me`` (the host's default) and ``the-bot``."""
    logins = {"ghp-mine-token": "me", "ghp-bot-token": "The-Bot"}
    asked, created = [], []

    def login(self):
        asked.append(self.token())
        return logins[self.token()]

    monkeypatch.setattr(GitHub, "login", login)
    monkeypatch.setattr(GitHub, "_cli_token", lambda self, *more: "")
    monkeypatch.setattr(GitHub, "read_repo", lambda self, path: None)
    monkeypatch.setattr(
        GitHub,
        "create_repo",
        lambda self, path, *_: created.append((path, self.token())) or f"https://github.com/{path}",
    )
    store = tokens.TokenStore(tmp_path)
    monkeypatch.setattr(tokens, "_store", store)
    store.add("github.com", "mine", "ghp-mine-token")
    store.add("github.com", "bot", "ghp-bot-token")
    return SimpleNamespace(store=store, asked=asked, created=created)


def test_an_account_is_found_by_its_login_and_never_replaced_by_another(accounts):
    assert forge_for("github.com", "the-bot").token() == "ghp-bot-token"
    assert forge_for("github.com").token() == "ghp-mine-token"  # nobody named: the default
    assert [t.login for t in accounts.store.all()] == ["me", "The-Bot"]
    accounts.asked.clear()
    assert forge_for("github.com", "the-bot").token() == "ghp-bot-token"
    assert accounts.asked == []  # the forge is asked once per token

    with pytest.raises(CiError, match="no login for someone on github.com"):
        forge_for("github.com", "someone").account_in_use("someone/x")
    accounts.store.update(accounts.store.all()[1].id, token="ghp-mine-token")
    assert forge_for("github.com", "the-bot").account_token() is None  # asked again: not theirs


async def test_a_repository_is_created_as_its_owner_or_as_the_named_account(services, accounts):
    agent = agent_with(services, "repos.create")
    approve = services.get("repos").forge_repos.approve
    for args, account, token in (
        ({"path": "the-bot/tool"}, "The-Bot", "ghp-bot-token"),
        ({"path": "an-org/tool"}, "me", "ghp-mine-token"),
        ({"path": "an-org/other", "account": "the-bot"}, "The-Bot", "ghp-bot-token"),
    ):
        answer = await ask(services, agent, "repos.forge_create", **args)
        assert answer["account"] == account
        assert f"as {account}" in items(services)[0].summary
        assert (await approve(answer["request"])).status == "done"
        assert accounts.created.pop() == (args["path"], token)
    for account, why in (("someone", "no login for someone"), ("--x", "invalid account")):
        with pytest.raises(ControlError, match=why):
            await ask(services, agent, "repos.forge_create", path="an-org/x", account=account)

    # The login goes away before the user approves: not created as somebody else.
    answer = await ask(services, agent, "repos.forge_create", path="the-bot/late")
    accounts.store.remove(accounts.store.all()[1].id)
    done = await approve(answer["request"])
    assert (done.status, accounts.created) == ("failed", []) and "no login" in done.error


def test_git_over_https_logs_in_as_the_account_of_the_repo(services, accounts):
    repos = services.get("repos")
    repo = Repo(
        id="r1", project_id="p", name="tool", url="https://github.com/the-bot/tool.git",
        default_branch="main", status="ready",
    )  # fmt: skip
    assert repos.remote(repo)[1] is None  # nobody named: this machine's credentials
    bot = repo.model_copy(update={"forge_account": "the-bot"})
    assert repos.remote(bot)[1].token == "ghp-bot-token"
    with pytest.raises(GitError, match="no login for someone"):
        repos.remote(repo.model_copy(update={"forge_account": "someone"}))
    # Over SSH the key decides. A push approved for one account is not made as another.
    ssh = bot.model_copy(update={"url": "git@github.com:the-bot/tool.git"})
    assert repos.remote(ssh)[1] is None
    assert repos._destination_key(bot) != repos._destination_key(repo)
