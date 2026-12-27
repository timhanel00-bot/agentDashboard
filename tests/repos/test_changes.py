"""Pull and merge requests through the host (PLAN.md 11.16): options that are off by default,
the user's approval, and what is sent being what was approved. No network: a fake forge."""

from __future__ import annotations

import asyncio

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.capabilities.registry import OPTION_OF, effective_capabilities, may_hand_out
from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.repos import changes
from agent_dashboard.repos.forges import CiError
from agent_dashboard.repos.forges.github import GitHub
from agent_dashboard.repos.forges.gitlab import GitLab
from agent_dashboard.repos.models import ChangeState, Repo, RepoPatch
from agent_dashboard.repos.service import RepoConflict
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent

OPTIONS = sorted(o for o, base in OPTION_OF.items() if base == "repos.manage")


class FakeForge:
    kind, change_mark = "github", "#"

    def __init__(self):
        self.account, self.head, self.calls = "me", "a" * 40, []
        self.pull = ChangeState(
            number=7, title="Old", body="Text", state="open", source="me:fix", target="dev",
            sha="b" * 40, web_url="https://forge/7",
        )  # fmt: skip

    def account_in_use(self, own):
        return self.account

    def open_changes(self, project, own):
        return [7]

    def fork_of(self, project):
        return {"me/lib": "up/lib"}.get(project, "")

    def branch_sha(self, project, branch):
        if branch != "fix":
            raise CiError("HTTP 404")
        return self.head

    def read_change(self, project, number):
        return self.pull.model_copy()

    def open_change(self, *args):
        self.calls.append(("open", *args))
        return 8, "https://forge/8"

    def __getattr__(self, name):
        def call(*args):
            self.calls.append((name, *args))
            return ""

        return call


@pytest.fixture
def forge(monkeypatch):
    fake = FakeForge()
    monkeypatch.setattr(changes, "forge_for", lambda host, account, token_id=None: fake)
    return fake


@pytest.fixture
def repo(services):
    repo = Repo(
        id=new_id(), project_id=services.projects.default_id(), name="lib",
        url="git@github.com:me/lib.git", default_branch="dev", status="ready",
        ci_project="up/lib",
    )  # fmt: skip
    return services.get("repos")._save(repo, insert=True)


def agent_with(services, *options, name="anyone"):
    return add_agent(
        services,
        name,
        options=AgentOptions(cross_project=True),
        capabilities=["repos.manage", *options],
    )


async def ask(services, agent, operation, **args):
    return await services.get("control").handle(agent.id, operation, {"repo": "lib", **args})


def items(services, kind, open_only=True):
    return [i for i in services.get("attention").list(open_only=open_only) if i.kind == kind]


OPEN = {"branch": "fix", "title": "Fix it", "body": "Because."}


async def test_repos_manage_alone_only_reads(services, repo, forge):
    agent = agent_with(services)
    assert (await ask(services, agent, "repos.pr_show"))["open"] == [7]
    shown = await ask(services, agent, "repos.pr_show", number=7)
    assert shown["project"] == "up/lib" and shown["change"]["title"] == "Old"
    for operation, args in (
        ("repos.publish", {"branch": "main"}),
        ("repos.pr_open", OPEN),
        ("repos.pr_edit", {"number": 7, "title": "New"}),
        ("repos.pr_close", {"number": 7}),
        ("repos.pr_comment", {"number": 7, "body": "hi"}),
        ("repos.pr_approve", {"number": 7}),
        ("repos.pr_automerge", {"number": 7}),
        ("repos.pr_merge", {"number": 7}),
        ("repos.set", {"change_project": "me/lib"}),
        ("repos.forge_create", {"path": "me/new"}),
        ("repos.forge_archive", {"path": "me/lib"}),
        ("repos.forge_delete", {"path": "me/lib"}),
    ):
        with pytest.raises(ControlDenied, match="switched off for you"):
            await ask(services, agent, operation, **args)
    assert not forge.calls and not items(services, "change")
    assert len(items(services, "option")) == len(OPTIONS)


async def test_a_missing_option_is_shown_once_and_announced_when_it_comes_on(services, repo, forge):
    agent = agent_with(services)
    for _ in range(2):
        with pytest.raises(ControlDenied):
            await ask(services, agent, "repos.pr_open", **OPEN)
    [item] = items(services, "option")
    assert item.agent == agent.id and item.summary.endswith("[option repos.pr]")
    services.graph.update_agent(agent.id, capabilities=["repos.manage", "repos.pr"])
    assert not items(services, "option")
    texts = [m.body for m in services.get("messaging").messages() if m.sender == "user"]
    assert any("repos.pr is switched on" in t for t in texts)
    assert (await ask(services, agent, "repos.pr_open", **OPEN))["account"] == "me"

    # Leaving an option off is an answer: the user is not asked again.
    with pytest.raises(ControlDenied):
        await ask(services, agent, "repos.pr_merge", number=7)
    services.get("attention").resolve(items(services, "option")[0].id)
    with pytest.raises(ControlDenied, match="not asked again"):
        await ask(services, agent, "repos.pr_merge", number=7)
    assert not items(services, "option")


async def test_options_need_their_base_and_only_the_user_grants_them(services):
    control = services.get("control")
    alone = add_agent(services, "alone", capabilities=["repos.merge"])
    assert effective_capabilities(alone) == set()
    boss = add_agent(services, "boss", options=AgentOptions(manager=True))
    worker = add_agent(services, "worker")
    await control.handle(
        boss.id, "agents.configure", {"node": worker.id, "capabilities": ["repos.manage"]}
    )
    for option in OPTIONS:
        with pytest.raises(ControlDenied, match="only the user"):
            await control.handle(
                boss.id,
                "agents.configure",
                {"node": worker.id, "capabilities": ["repos.manage", option]},
            )


async def test_open_waits_for_the_user_and_sends_what_was_approved(services, repo, forge):
    agent = agent_with(services, "repos.pr")
    answer = await ask(services, agent, "repos.pr_open", **OPEN, draft=True)
    assert answer["result"] == "waiting for the user" and not forge.calls
    [item] = items(services, "change")
    assert (
        "open a pull request IN up/lib: from me/lib:fix into up/lib:dev, as me: Fix it"
        in item.summary
    )
    service = services.get("repos").changes
    done = await service.approve(answer["request"])
    assert (done.status, done.number, done.url) == ("done", 8, "https://forge/8")
    assert forge.calls == [("open", "up/lib", "me/lib", "fix", "dev", "Fix it", "Because.", True)]
    assert not items(services, "change")
    with pytest.raises(RepoConflict):
        await service.approve(answer["request"])


async def test_a_request_that_stays_in_a_fork_says_so(services, repo, forge):
    repo.ci_project = None
    services.get("repos")._save(repo)
    agent = agent_with(services, "repos.pr")
    answer = await ask(services, agent, "repos.pr_open", **OPEN)
    req = services.get("repos").changes.get(answer["request"])
    assert req.project == "me/lib" and req.project_fork_of == "up/lib"
    [item] = items(services, "change")
    assert "IN me/lib (a fork of up/lib): from me/lib:fix into me/lib:dev" in item.summary


async def test_close_waits_for_the_user_and_closes_without_merging(services, repo, forge):
    agent = agent_with(services, "repos.close")
    answer = await ask(services, agent, "repos.pr_close", number=7, reason="superseded by #9")
    assert answer["result"] == "waiting for the user" and not forge.calls
    [item] = items(services, "change")
    assert "close #7 without merging" in item.summary
    done = await services.get("repos").changes.approve(answer["request"])
    assert done.status == "done" and forge.calls == [("close_change", "up/lib", 7)]


async def test_two_clicks_send_once(services, repo, forge):
    agent = agent_with(services, "repos.comment")
    request = (await ask(services, agent, "repos.pr_comment", number=7, body="hi"))["request"]
    service = services.get("repos").changes
    results = await asyncio.gather(
        service.approve(request), service.approve(request), return_exceptions=True
    )
    assert sum(isinstance(r, RepoConflict) for r in results) == 1
    assert forge.calls == [("comment", "up/lib", 7, "hi")]


async def test_reject_sends_nothing(services, repo, forge):
    agent = agent_with(services, "repos.merge")
    request = (await ask(services, agent, "repos.pr_merge", number=7))["request"]
    assert (await services.get("repos").changes.reject(request)).status == "rejected"
    assert not forge.calls and not items(services, "change")


@pytest.mark.parametrize(
    "option,operation,args,change,error",
    [
        ("repos.pr", "repos.pr_open", OPEN, {"head": "c" * 40}, "moved on the forge"),
        ("repos.pr", "repos.pr_open", OPEN, {"account": "other"}, "would act as other"),
        ("repos.pr", "repos.pr_edit", {"number": 7, "title": "N"}, {"body": "x"}, "was changed"),
        ("repos.merge", "repos.pr_merge", {"number": 7}, {"sha": "c" * 40}, "other commits"),
        ("repos.approve", "repos.pr_approve", {"number": 7}, {"target": "main"}, "other commits"),
        ("repos.automerge", "repos.pr_automerge", {"number": 7}, {"state": "closed"}, "closed"),
        ("repos.close", "repos.pr_close", {"number": 7}, {"state": "merged"}, "merged"),
    ],
)
async def test_refused_when_it_changed_after_the_request(
    services, repo, forge, option, operation, args, change, error
):
    agent = agent_with(services, option)
    request = (await ask(services, agent, operation, **args))["request"]
    for name, value in change.items():
        setattr(forge if name in ("head", "account") else forge.pull, name, value)
    result = await services.get("repos").changes.approve(request)
    assert result.status == "failed" and error in result.error and not forge.calls
    [shown] = items(services, "error")
    assert "failed after your approval" in shown.summary and error in shown.summary


async def test_invalid_requests_never_reach_the_user(services, repo, forge):
    agent = agent_with(services, "repos.pr", "repos.merge")
    for args, message in (
        ({**OPEN, "branch": "agents/x/fix"}, "publish the branch first"),
        ({**OPEN, "branch": "gone"}, "404"),
        ({**OPEN, "title": "two\nlines"}, "one line"),
    ):
        with pytest.raises(ControlError, match=message):
            await ask(services, agent, "repos.pr_open", **args)
    with pytest.raises(ControlError, match="nothing would change"):
        await ask(services, agent, "repos.pr_edit", number=7, title="Old")
    forge.pull.state = "merged"
    with pytest.raises(ControlError, match="is merged"):
        await ask(services, agent, "repos.pr_merge", number=7)
    assert not items(services, "change")


async def test_interrupted_requests_are_never_sent_again(services, repo, forge):
    agent = agent_with(services, "repos.merge")
    service = services.get("repos").changes
    request = (await ask(services, agent, "repos.pr_merge", number=7))["request"]
    service._claim(request, "running")
    service.resume()
    assert service.get(request).status == "failed" and not forge.calls


# ---------------------------------------------------------------------- what the forges get


class FakeHttp:
    def __init__(self, answers):
        self.answers, self.sent = answers, []

    def get(self, path, params=None, raw=False):
        return self.answers[path], {}

    def send(self, method, path, body):
        self.sent.append((method, path, body))
        return self.answers.get(path, {})


def test_github_opens_from_a_fork_and_pins_the_commit():
    gh = GitHub("github.com")
    gh._http = http = FakeHttp(
        {
            "repos/up/lib/pulls": {"number": 1, "html_url": "u"},
            "repos/up/lib/pulls/1": {"node_id": "N", "html_url": "u"},
            "https://api.github.com/graphql": {"errors": [{"message": "Auto merge is off"}]},
        }
    )
    assert gh.open_change("up/lib", "me/lib", "fix", "dev", "T", "B", True) == (1, "u")
    assert http.sent[-1][2] == {
        "head": "me:fix", "base": "dev", "title": "T", "body": "B", "draft": True,
    }  # fmt: skip
    gh.merge("up/lib", 1, "abc", "squash")
    assert http.sent[-1] == (
        "PUT", "repos/up/lib/pulls/1/merge", {"merge_method": "squash", "sha": "abc"},
    )  # fmt: skip
    gh.close_change("up/lib", 1)
    assert http.sent[-1] == ("PATCH", "repos/up/lib/pulls/1", {"state": "closed"})
    with pytest.raises(CiError, match="Auto merge is off"):
        gh.automerge("up/lib", 1, "abc", "merge")


def test_gitlab_opens_from_a_fork_and_never_merges_by_accident():
    gl = GitLab("gitlab.example.org")
    gl._http = http = FakeHttp(
        {
            "projects/up%2Flib": {"id": 5},
            "projects/me%2Flib/merge_requests": {"iid": 2, "web_url": "u"},
        }
    )
    assert gl.open_change("up/lib", "me/lib", "fix", "dev", "T", "B", True) == (2, "u")
    assert http.sent[-1][2]["target_project_id"] == 5
    assert http.sent[-1][2]["title"] == "Draft: T"
    gl.automerge("up/lib", 2, "abc", "merge")
    body = http.sent[-1][2]
    assert body["auto_merge"] and body["merge_when_pipeline_succeeds"] and body["sha"] == "abc"
    gl.close_change("up/lib", 2)
    assert http.sent[-1][0] == "PUT" and http.sent[-1][2] == {"state_event": "close"}
    with pytest.raises(CiError, match="no rebase"):
        gl.merge("up/lib", 2, "abc", "rebase")


def test_another_account_than_the_one_set_is_refused(monkeypatch):
    for login, ok in (("Bot", True), ("me", False)):
        gh = GitHub("github.com", "bot")
        gh._http = FakeHttp({"user": {"login": login}})
        if ok:
            assert gh.account_in_use("me/lib") == "Bot"
        else:
            with pytest.raises(CiError, match="no login for bot"):
                gh.account_in_use("me/lib")


def test_a_token_that_may_not_read_its_user_acts_as_the_account_or_owner():
    class Refusing:
        def get(self, path, params=None):
            raise CiError(f"GitLab HTTP 403 for {path}", 403)

    for account, expected in ((None, "th"), ("bot", "bot")):
        gl = GitLab("gitlab.example", account)
        gl._http = Refusing()
        assert gl.account_in_use("th/lib") == expected

    class Unauthorized:
        def get(self, path, params=None):
            raise CiError(f"GitLab HTTP 401 for {path}", 401)

    gl = GitLab("gitlab.example")
    gl._http = Unauthorized()
    with pytest.raises(CiError, match="401"):
        gl.account_in_use("th/lib")


async def test_the_change_project_takes_changes_into_the_fork(services, repo, forge):
    repos = services.get("repos")
    agent = agent_with(services, "repos.pr")
    await repos.update(repo.id, RepoPatch(change_project="me/lib"))
    await ask(services, agent, "repos.pr_open", **OPEN)
    (req,) = services.get("repos").changes.list(repo.project_id)
    assert (req.project, req.source_project) == ("me/lib", "me/lib")
    await repos.update(repo.id, RepoPatch(change_project=None))
    assert repos.get(repo.id).change_project is None and repos.get(repo.id).ci_project == "up/lib"


async def test_repos_manage_reaches_the_forge_of_every_repo_in_the_project(
    services, repo, forge, monkeypatch
):
    from agent_dashboard.domain.graph import GroupNode  # noqa: PLC0415
    from agent_dashboard.repos import ci  # noqa: PLC0415

    def group(name):
        return services.graph.mutate(lambda s: s.add_node(GroupNode(id=new_id(), name=name)))

    task, sibling = group("Task"), group("Other team")
    repos = services.get("repos")
    repos._save(
        repo.model_copy(update={"id": new_id(), "name": "side", "level": sibling.id}), insert=True
    )
    # A task's lead sits in the task's group, below "lib" (project level) and beside "side".
    lead = add_agent(
        services, "lead", parent=task.id,
        capabilities=["repos.manage", "repos.pr", "repos.comment"],
    )  # fmt: skip
    read = []

    def failed_jobs(
        url,
        out,
        number,
        branch,
        project,
        default_branch,
        change_project,
        token_id=None,
        account=None,
    ):
        read.append(number)
        return {"forge": "github", "project": project, "contexts": [], "errors": []}

    monkeypatch.setattr(ci, "failed_jobs", failed_jobs)
    for name in ("lib", "side"):
        assert (await ask(services, lead, "repos.ci", repo=name, mr=244))["project"] == "up/lib"
        assert (await ask(services, lead, "repos.pr_show", repo=name))["open"] == [7]
        # Forge writes reach the approval step, as everywhere.
        asked = await ask(services, lead, "repos.pr_comment", repo=name, number=7, body="hi")
        assert asked["result"] == "waiting for the user"
    assert read == [244, 244] and not forge.calls and len(items(services, "change")) == 2
    listed = await services.get("control").handle(lead.id, "repos.list", {})
    assert sorted((r["name"], r["you_manage"], r["you_reach_forge"]) for r in listed["repos"]) == [
        ("lib", False, True),
        ("side", False, True),
    ]
    # What changes what other teams have in the dashboard keeps the level rule.
    for name in ("lib", "side"):
        for operation, args in (
            ("repos.drop", {"branch": "agents/someone/fix"}),
            ("repos.bundle", {"bundle": "kit"}),
        ):
            with pytest.raises(ControlDenied, match="not at your level or below: you can still"):
                await ask(services, lead, operation, repo=name, **args)
    with pytest.raises(ControlDenied, match="not at your level or below: you can still"):
        await ask(services, lead, "repos.share", repo="lib")
    with pytest.raises(ControlError, match="no repo 'side' you can see"):
        await ask(services, lead, "repos.share", repo="side")
    assert services.get("sharing").list() == []
    # Without repos.manage nothing is read, as before.
    plain = add_agent(services, "plain", parent=task.id)
    for operation in ("repos.ci", "repos.pr_show", "repos.fetch"):
        with pytest.raises(ControlDenied, match="repos.manage"):
            await ask(services, plain, operation)
    # Another project's repo stays out of reach.
    other = services.projects.create("second")
    repos._save(
        repo.model_copy(update={"id": new_id(), "project_id": other.id, "name": "far"}), insert=True
    )
    for operation in ("repos.ci", "repos.pr_show"):
        with pytest.raises(ControlError, match="no repo 'far' you can see"):
            await ask(services, lead, operation, repo="far")
    assert read == [244, 244]


async def test_a_fork_opens_changes_in_the_upstream_its_entry_names(services, repo, forge):
    plain = add_agent(services, "plain", capabilities=["repos.manage", "repos.pr"])
    repos = services.get("repos")
    for named in ({}, {"target_project": "up/lib"}):
        req = await ask(services, plain, "repos.pr_open", **OPEN, **named)
        assert req["project"] == "up/lib"
        [item] = items(services, "change")
        assert "up/lib" in item.summary  # the user sees where it goes before approving
        assert (await repos.changes.approve(req["request"])).status == "done"
        assert forge.calls[-1][1:3] == ("up/lib", "me/lib")
    # The entry changed after the request: what the user saw no longer holds.
    req = await ask(services, plain, "repos.pr_open", **OPEN)
    repos._update(repo.id, change_project="else/lib")
    done = await repos.changes.approve(req["request"])
    assert done.status == "failed" and "another project" in done.error
    # Without the capability nothing is sent, although the user approved.
    repos._update(repo.id, change_project=None)
    req = await ask(services, plain, "repos.pr_open", **OPEN)
    services.graph.update_agent(plain.id, capabilities=["repos.manage"])
    done = await repos.changes.approve(req["request"])
    assert done.status == "failed" and "may no longer" in done.error
    assert len(forge.calls) == 2


async def test_a_target_the_entry_does_not_name_needs_cross_project(services, repo, forge):
    from agent_dashboard.capabilities.feature import control_instructions

    plain = add_agent(services, "plain", capabilities=["repos.manage", "repos.pr"])
    cross = agent_with(services, "repos.pr")
    for agent, enabled in ((plain, False), (cross, True)):
        ops = (await services.get("control").handle(agent.id, "control.list", {}))["operations"]
        op = next(o for o in ops if o["operation"] == "repos.pr_open")
        assert ("target_project" in op["args"]) == enabled
        assert ("target_project" in control_instructions(agent)) == enabled
    with pytest.raises(ControlError, match="go to up/lib; another target needs"):
        await ask(services, plain, "repos.pr_open", **OPEN, target_project="another/lib")
    assert not items(services, "change")
    with pytest.raises(ControlError, match="invalid project"):
        await ask(services, cross, "repos.pr_open", **OPEN, target_project="https://other/repo")
    req = await ask(services, cross, "repos.pr_open", **OPEN, target_project="team/sub/lib")
    repos = services.get("repos")
    assert (await repos.changes.approve(req["request"])).status == "done"
    assert forge.calls[0][1:3] == ("team/sub/lib", "me/lib")
    assert (await ask(services, cross, "repos.pr_show"))["project"] == "up/lib"
    assert repos.get(repo.id).change_project is None
    [listed] = (await services.get("control").handle(cross.id, "repos.list", {}))["repos"]
    assert listed["targets_differ"] and listed["push_project"] == "me/lib"
    assert listed["ci_project"] == listed["change_project"] == "up/lib"


def test_an_orchestrator_publishes_only_when_the_user_switched_it_on(services):
    agent = add_agent(
        services,
        "boss",
        options=AgentOptions(manager=True),
        capabilities=["repos.manage", "repos.publish"],
    )
    assert "repos.publish" in effective_capabilities(agent)
    without = add_agent(
        services, "lead", options=AgentOptions(manager=True), capabilities=["repos.manage"]
    )
    assert "repos.publish" not in effective_capabilities(without)
    assert not may_hand_out(without, "repos.publish")
