"""Repos (PLAN.md 11.10): the whole flow against a local bare "forge", and the rules that
protect the user's remote repos. No network: the forge is a bare repo in the test's temp dir."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.domain.graph import GroupNode
from agent_dashboard.repos.git import check_url
from agent_dashboard.repos.models import RepoCreate
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent, shared_root

PR_ACTIONS = ("show", "open", "edit", "close", "comment", "approve", "automerge", "merge")

GIT_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


def git(cwd, *args) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(work, name, text="x"):
    (work / name).write_text(text)
    git(work, "add", name)
    git(work, "commit", "-q", "-m", f"add {name}")
    return git(work, "rev-parse", "HEAD")


@pytest.fixture
def forge(tmp_path):
    """A bare 'forge' repo with one commit on main, and a work clone to change it."""
    bare = tmp_path / "forge.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    work = tmp_path / "upstream-work"
    git(tmp_path, "clone", "-q", str(bare), str(work))
    git(work, "checkout", "-q", "-b", "main")
    commit(work, "README")
    git(work, "push", "-q", "origin", "main")
    return bare, work


async def add_repo(services, url, **fields):
    repos = services.get("repos")
    body = RepoCreate(project_id=services.projects.default_id(), url=str(url), **fields)
    repo = await repos.create(body)
    await repos.drain()
    repo = repos.get(repo.id)
    assert repo.status == "ready", repo.error
    return repo


async def anet(services, agent, *args, cwd=None):
    """Run the published anet as the agent; meanwhile act as the dashboard's poller."""
    router = services.get("messaging")
    box = services.runtimes.get("fake").mailbox_dir(services.graph.get_agent(agent.id))
    env = {**GIT_ENV, "AGENT_NET_DIR": str(box)}
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        str(shared_root(services) / "bin" / "anet"),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        cwd=cwd,
    )
    task = asyncio.ensure_future(proc.communicate())
    while not task.done():
        await router.process_outbox(agent.id)
        await router.drain()
        await asyncio.sleep(0.05)
    out, err = await task
    return proc.returncode, out.decode(), err.decode()


async def test_whole_flow(services, forge, tmp_path):
    bare, work = forge
    repos = services.get("repos")
    attention = services.get("attention")
    repo = await add_repo(services, bare)
    assert repo.default_branch == "main" and repo.protected == ["main"]
    mirror = shared_root(services) / "repos" / "forge.git"
    assert mirror.is_dir()

    # Upstream moves; a fetch brings it into the mirror.
    new_main = commit(work, "two")
    git(work, "push", "-q", "origin", "main")
    repo, moved = await repos.fetch(repo.id)
    assert repo.error is None and "main" in moved
    branches = await repos.branches(repo.id)
    assert [(b.name, b.sha) for b in branches.upstream] == [("main", new_main)]

    # An agent clones the mirror, works on a branch and hands it in.
    worker = add_agent(services, "Worker One")
    ctl = add_agent(services, "controller", capabilities=["repos.manage", "repos.publish"])
    for agent in (worker, ctl):
        await services.sessions.start_agent(agent.id)
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(mirror), str(clone))
    git(clone, "checkout", "-q", "-b", "fix")
    fix = commit(clone, "fix.txt")
    code, out, err = await anet(services, worker, "repo", "submit", "forge", cwd=clone)
    assert code == 0, err
    assert "agents/worker-one/fix" in out
    agents = (await repos.branches(repo.id)).agents
    assert [(b.name, b.agent, b.sha) for b in agents] == [("agents/worker-one/fix", worker.id, fix)]
    # The staged bundle left the outbox.
    box = services.runtimes.get("fake").mailbox_dir(services.graph.get_agent(worker.id))
    assert not any((box / "outbox" / "files").iterdir())

    # The controller asks to publish; policy ask waits for the user.
    code, out, err = await anet(services, ctl, "repo", "publish", "forge", "agents/worker-one/fix")
    assert code == 0, err
    assert "waiting for the user" in out
    [req] = repos.requests(repo.project_id)
    assert req.status == "pending" and req.target == "fix" and req.requested_by == ctl.id
    assert [c.sha for c in req.commits] == [fix]
    item = attention.get(req.attention)
    assert item.kind == "publish" and item.agent == ctl.id
    assert git(bare, "branch", "--list", "fix") == ""

    req = await repos.approve(req.id)
    assert req.status == "published", req.error
    assert git(bare, "rev-parse", "refs/heads/fix") == fix
    assert attention.get(req.attention).resolved_at is not None
    notes = [m for m in services.get("messaging").messages() if ctl.id in m.recipients]
    assert any("published" in m.body for m in notes)


async def test_agents_edit_repo_entries_only_with_repos_configure(services):
    from agent_dashboard.capabilities.operations import OPERATIONS

    names = {n for n in OPERATIONS if n.startswith("repos.")}
    assert names == {
        "repos.add",
        "repos.set",
        "repos.remove",
        "repos.forge_create",
        "repos.forge_archive",
        "repos.forge_delete",
        "repos.list",
        "repos.submit",
        "repos.fetch",
        "repos.ci",
        "repos.publish",
        "repos.delete_branch",
        "repos.drop",
        "repos.share",
        "repos.unshare",
        "repos.bundle",
        *(f"repos.pr_{a}" for a in PR_ACTIONS),
    }
    assert {OPERATIONS[n].capability for n in ("repos.add", "repos.set", "repos.remove")} == {
        "repos.configure"
    }
    agent = add_agent(services, "a", capabilities=["repos.manage"])
    with pytest.raises(ControlDenied, match="switched off for you"):
        await services.get("control").handle(agent.id, "repos.add", {"url": "/x"})
    plain = add_agent(services, "b")
    with pytest.raises(ControlDenied, match="repos.manage"):
        await services.get("control").handle(plain.id, "repos.fetch", {"repo": "x"})


async def test_every_publish_of_an_agent_waits_for_the_user(services, forge):
    bare, _ = forge
    repos = services.get("repos")
    repo = await add_repo(services, bare)
    # A repo stored when there still was a setting to publish without asking.
    data = json.loads(repo.model_dump_json()) | {"publish": "auto"}
    services.store.execute("UPDATE repos SET data=? WHERE id=?", [json.dumps(data), repo.id])
    repo = repos.get(repo.id)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    marks = {
        ("main", False): "UPDATE a branch (fast-forward): main -> main (protected branch) in",
        ("other", True): "PUSH A NEW BRANCH: main -> other in forge",
        ("other", False): "PUSH A NEW BRANCH: main -> other in forge",
    }
    for (target, force), mark in marks.items():
        req = await repos.request_publish(ctl, repo, "main", target, force, "why")
        assert req.status == "pending"
        summary = services.get("attention").get(req.attention).summary
        assert mark in summary and "no pull or merge request is opened" in summary
    assert "other" not in git(bare, "for-each-ref")


async def test_a_publish_request_says_whether_it_creates_updates_or_overwrites(services, forge):
    bare, work = forge
    repos = services.get("repos")
    repo = await add_repo(services, bare)
    git(work, "checkout", "-q", "-b", "side")
    lost = commit(work, "side.txt")
    git(work, "push", "-q", "origin", "side")
    await repos.fetch(repo.id)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    new = await repos.request_publish(ctl, repo, "main", "fresh", False, "")
    ahead = await repos.request_publish(ctl, repo, "main", "main", False, "")
    diverged = await repos.request_publish(ctl, repo, "main", "side", False, "")
    forced = await repos.request_publish(ctl, repo, "main", "side", True, "")
    assert [r.push for r in (new, ahead, diverged, forced)] == [
        "new",
        "fast_forward",
        "diverged",
        "force",
    ]
    assert [c.sha for c in forced.overwrites] == [lost] and not diverged.overwrites
    summary = services.get("attention").get(forced.attention).summary
    assert "FORCE-PUSH (overwrites 1 commit(s) on the forge): main -> side" in summary


async def test_push_goes_only_to_the_repos_url(services, forge, tmp_path):
    bare, _ = forge
    repos = services.get("repos")
    repo = await add_repo(services, bare)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    other = tmp_path / "elsewhere.git"
    git(tmp_path, "init", "-q", "--bare", str(other))
    control = services.get("control")
    with pytest.raises(ControlError, match="unknown argument"):
        await control.handle(
            ctl.id, "repos.publish", {"repo": "forge", "branch": "main", "url": str(other)}
        )
    result = await control.handle(
        ctl.id, "repos.publish", {"repo": "forge", "branch": "main", "target": "copy"}
    )
    assert result["result"] == "waiting for the user"
    assert (await repos.approve(result["request"])).status == "published"
    assert git(other, "for-each-ref") == ""
    assert git(bare, "rev-parse", "refs/heads/copy")
    assert repos.get(repo.id).url == str(bare)


@pytest.mark.parametrize(
    "url",
    [
        "-oProxyCommand=x",
        "ext::sh -c x",
        "http://example.com/x.git",
        "https://user:token@example.com/x.git",
        "ssh://-oProxyCommand=x/y",
        "relative/path",
        "fd::3",
        "https://example.com/a b",
    ],
)
def test_bad_urls_are_refused(url):
    with pytest.raises(ValueError):
        check_url(url)


def test_good_urls_pass():
    for url in (
        "https://github.com/a/b.git",
        "ssh://git@host/a/b",
        "git@github.com:a/b.git",
        "file:///srv/x.git",
        "/srv/x.git",
    ):
        assert check_url(url) == url


async def test_bad_branch_names_are_refused(services, forge):
    bare, _ = forge
    repo = await add_repo(services, bare)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    control = services.get("control")
    for target in ("-f", "a..b", "x.lock", "a b", "HEAD", "agents/x/y", "refs/heads/x"):
        with pytest.raises(ControlError):
            await control.handle(
                ctl.id, "repos.publish", {"repo": repo.name, "branch": "main", "target": target}
            )


async def test_submit_never_overwrites_another_agents_ref(services, forge, tmp_path):
    bare, _ = forge
    repos = services.get("repos")
    repo = await add_repo(services, bare)
    mirror = shared_root(services) / "repos" / "forge.git"
    first = add_agent(services, "twin")
    second = add_agent(services, "twin")  # same name, so the same natural slug
    clone = tmp_path / "c"
    git(tmp_path, "clone", "-q", str(mirror), str(clone))
    sha = git(clone, "rev-parse", "HEAD")
    a = await repos.submit(first, "forge", "b", sha, None, None)
    b = await repos.submit(second, "forge", "b", sha, None, None)
    assert a["ref"] == "refs/heads/agents/twin/b"
    assert b["ref"] != a["ref"] and b["ref"].startswith("refs/heads/agents/twin-")
    owners = {br.name: br.agent for br in (await repos.branches(repo.id)).agents}
    assert owners == {"agents/twin/b": first.id, b["branch"]: second.id}


async def test_repos_of_other_levels_are_invisible(services, forge):
    bare, _ = forge
    group = services.graph.mutate(lambda s: s.add_node(GroupNode(id=new_id(), name="team")))
    await add_repo(services, bare, level=group.id)
    outside = add_agent(services, "outside")
    inside = add_agent(services, "inside", parent=group.id)
    control = services.get("control")
    assert (await control.handle(outside.id, "repos.list", {}))["repos"] == []
    listed = (await control.handle(inside.id, "repos.list", {}))["repos"]
    assert [r["name"] for r in listed] == ["forge"]


# ---------------------------------------------------------------------- sharing a repo


def _group(services, name="team"):
    return services.graph.mutate(lambda s: s.add_node(GroupNode(id=new_id(), name=name)))


async def test_checkout_share_follows_the_ref(services, forge):
    bare, work = forge
    repos = services.get("repos")
    group = _group(services)
    repo = await add_repo(services, bare, level=group.id)
    ctl = add_agent(services, "ctl", parent=group.id, capabilities=["repos.manage"])
    result = await services.get("control").handle(ctl.id, "repos.share", {"repo": "forge"})
    tree = shared_root(services) / result["path"]
    assert result["path"] == f"links/group/{group.id}/forge"
    assert (tree / "README").read_text() == "x"
    # It is an entry of the sharing service, seen by the group's members.
    member = add_agent(services, "member", parent=group.id)
    effective = services.get("sharing").effective(member.id)
    assert [(s.name, s.source_kind) for s in effective] == [("forge", "repo")]
    assert repos.get(repo.id).shares[0].form == "checkout"
    # Upstream moves; after a fetch the checkout shows the new tree.
    commit(work, "two", "new file")
    git(work, "push", "-q", "origin", "main")
    await repos.fetch(repo.id)
    assert (tree / "two").read_text() == "new file"
    await services.get("control").handle(ctl.id, "repos.unshare", {"repo": "forge"})
    assert not tree.exists() and repos.get(repo.id).shares == []


async def test_agent_shares_only_at_its_own_level(services, forge):
    bare, _ = forge
    group = _group(services)
    await add_repo(services, bare)  # home: the top level
    top = add_agent(services, "top", capabilities=["repos.manage"])
    inside = add_agent(services, "inside", parent=group.id, capabilities=["repos.manage"])
    control = services.get("control")
    with pytest.raises(ControlError, match="unknown argument"):
        await control.handle(top.id, "repos.share", {"repo": "forge", "level": group.id})
    # A repo whose home is another level (here: above the caller) cannot be shared.
    with pytest.raises(ControlDenied):
        await control.handle(inside.id, "repos.share", {"repo": "forge"})
    assert services.get("sharing").list() == []
    # At its own level it works.
    result = await control.handle(top.id, "repos.share", {"repo": "forge", "form": "mirror"})
    assert result["level"] == {"kind": "project", "id": top.project}


async def test_agent_cannot_change_a_users_bundle(services, forge):
    from agent_dashboard.sharing.models import BundleBody, BundleEntry

    bare, _ = forge
    await add_repo(services, bare)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage"])
    store = services.get("sharing").bundles
    mine = store.put(None, BundleBody(name="Mine", entries=[BundleEntry(path="/tmp")]))
    control = services.get("control")
    with pytest.raises(ControlDenied, match="written by the user"):
        await control.handle(ctl.id, "repos.bundle", {"bundle": "Mine", "repo": "forge"})
    assert store.get(mine.id).entries == mine.entries
    result = await control.handle(ctl.id, "repos.bundle", {"bundle": "Code", "repo": "forge"})
    made = store.get(result["bundle"])
    assert made.managed_by == "repos" and made.entries[0].repo == "forge"
    # Placing it at a group shares the repo there.
    group = _group(services)
    applied = await services.get("sharing").apply_bundle(made.id, "group", group.id, [])
    assert applied.errors == [] and applied.shares[0].source_kind == "repo"


# ---------------------------------------------------------------------- handing over (down)


def _manager(services, name, parent=None, **fields):
    from agent_dashboard.domain.graph import AgentOptions

    return add_agent(services, name, parent=parent, options=AgentOptions(manager=True), **fields)


async def test_repo_controller_hands_a_repo_down_to_a_group(services, forge):
    bare, _ = forge
    outer = _group(services, "outer")
    inner = services.graph.mutate(
        lambda s: s.add_node(GroupNode(id=new_id(), name="inner", parent=outer.id))
    )
    await add_repo(services, bare)  # home: the top level
    ctl = add_agent(services, "ctl", capabilities=["repos.manage"])
    member = add_agent(services, "member", parent=inner.id)
    control = services.get("control")
    # Before: the member sees the top-level repo anyway; a repo of the outer group it does not.
    result = await control.handle(
        ctl.id, "repos.share", {"repo": "forge", "form": "mirror", "at": "inner"}
    )
    assert result["level"] == {"kind": "group", "id": inner.id}
    effective = services.get("sharing").effective(member.id)
    assert [s.name for s in effective] == ["forge.git"]
    await control.handle(ctl.id, "repos.unshare", {"repo": "forge", "at": inner.id})
    assert services.get("sharing").effective(member.id) == []


async def test_hand_over_never_goes_up_or_sideways(services, forge):
    bare, _ = forge
    team = _group(services, "team")
    other = _group(services, "other")
    await add_repo(services, bare, level=team.id)
    ctl = add_agent(services, "ctl", parent=team.id, capabilities=["repos.manage"])
    control = services.get("control")
    # Up (the top level) and into a sibling group of its own group: refused.
    for at in ("other", other.id):
        with pytest.raises(ControlDenied, match="not at your level or below"):
            await control.handle(ctl.id, "repos.share", {"repo": "forge", "at": at})
    assert services.get("sharing").list() == []
    # Naming its own group is its own level.
    result = await control.handle(ctl.id, "repos.share", {"repo": "forge", "at": "team"})
    assert result["level"] == {"kind": "group", "id": team.id}
    # From inside a nested group, the enclosing group is above: refused.
    inner = services.graph.mutate(
        lambda s: s.add_node(GroupNode(id=new_id(), name="inner", parent=team.id))
    )
    deep = add_agent(services, "deep", parent=inner.id, capabilities=["repos.manage"])
    with pytest.raises(ControlDenied, match="not at your level or below"):
        await control.handle(deep.id, "repos.share", {"repo": "forge", "at": "team"})


async def test_managers_hand_over_the_repos_they_see(services, forge):
    from agent_dashboard.domain.graph import AgentOptions

    bare, _ = forge
    team = _group(services)
    await add_repo(services, bare)
    boss = _manager(services, "boss")
    worker = add_agent(services, "worker", parent=team.id)
    plain = add_agent(services, "plain")
    coord = add_agent(services, "coord", options=AgentOptions(coordinator=True))
    control = services.get("control")
    for agent in (plain, coord):
        with pytest.raises(ControlDenied, match="manager"):
            await control.handle(agent.id, "repos.share", {"repo": "forge", "at": "team"})
    result = await control.handle(
        boss.id, "repos.share", {"repo": "forge", "form": "mirror", "at": "worker"}
    )
    assert result["level"] == {"kind": "agent", "id": worker.id}
    # A repo of a group the manager does not see stays out of reach.
    hidden = _group(services, "hidden")
    sub = _manager(services, "sub", parent=team.id)
    with pytest.raises(ControlDenied):
        await control.handle(sub.id, "repos.share", {"repo": "forge", "at": hidden.id})


async def test_bundles_are_placed_by_managers_and_repo_controllers(
    services, forge, tmp_path, monkeypatch
):
    from agent_dashboard.sharing.models import BundleBody, BundleEntry

    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(tmp_path))
    bare, _ = forge
    await add_repo(services, bare)
    team = _group(services)
    member = add_agent(services, "member", parent=team.id)
    ctl = add_agent(services, "ctl", capabilities=["repos.manage"])
    boss = _manager(services, "boss")
    plain = add_agent(services, "plain")
    control = services.get("control")
    store = services.get("sharing").bundles
    made = await control.handle(
        ctl.id, "repos.bundle", {"bundle": "code", "repo": "forge", "form": "mirror"}
    )
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("a")
    users = store.put(
        None,
        BundleBody(
            name="users",
            entries=[
                BundleEntry(path=str(docs)),
                BundleEntry(path=str(docs), name="mounted", via="mount"),
                BundleEntry(repo="forge", as_="mirror"),
            ],
        ),
    )
    listed = (await control.handle(ctl.id, "bundles.list", {}))["bundles"]
    assert [b["name"] for b in listed] == ["code"]
    with pytest.raises(ControlDenied, match="written by the user"):
        await control.handle(ctl.id, "bundles.place", {"bundle": "users", "at": "team"})
    with pytest.raises(ControlDenied):
        await control.handle(plain.id, "bundles.place", {"bundle": "code", "at": "team"})
    placed = await control.handle(ctl.id, "bundles.place", {"bundle": made["bundle"], "at": "team"})
    assert placed["errors"] == [] and [p["name"] for p in placed["placed"]] == ["forge.git"]
    # The manager hands the user's bundle to the member; the mount is left to the user.
    placed = await control.handle(boss.id, "bundles.place", {"bundle": users.id, "at": "member"})
    assert len(placed["errors"]) == 1 and "mount" in placed["errors"][0], placed
    names = sorted(s.name for s in services.get("sharing").effective(member.id))
    assert names == ["docs", "forge.git", "forge.git"]


async def test_control_list_offers_hand_over_only_where_it_works(services):
    from agent_dashboard.domain.graph import AgentOptions

    control = services.get("control")
    wanted = {"repos.share", "repos.unshare", "bundles.list", "bundles.place"}
    for agent, offered in (
        (add_agent(services, "plain"), False),
        (add_agent(services, "coord", options=AgentOptions(coordinator=True)), False),
        (_manager(services, "boss"), True),
        (add_agent(services, "ctl", capabilities=["repos.manage"]), True),
    ):
        result = await control.handle(agent.id, "control.list", {})
        names = {o["operation"] for o in result["operations"]}
        assert (wanted <= names) is offered and (wanted & names == set()) is (not offered)


async def test_repos_manage_fetches_and_publishes_repos_outside_its_level(services, forge):
    bare, _ = forge
    task, sibling = _group(services, "task"), _group(services, "other")
    await add_repo(services, bare)  # home: the project level, above the task
    await add_repo(services, bare, name="side", level=sibling.id)
    lead = add_agent(
        services, "lead", parent=task.id, capabilities=["repos.manage", "repos.publish"]
    )
    control = services.get("control")
    for name in ("forge", "side"):
        fetched = await control.handle(lead.id, "repos.fetch", {"repo": name})
        assert fetched["status"] == "ready" and fetched["last_fetch_at"]
        asked = await control.handle(
            lead.id, "repos.publish", {"repo": name, "branch": "main", "target": "other"}
        )
        assert asked["result"] == "waiting for the user"
    assert "other" not in git(bare, "for-each-ref")
    # Publishing still needs its own option.
    reader = add_agent(services, "reader", parent=task.id, capabilities=["repos.manage"])
    with pytest.raises(ControlDenied, match="switched off for you"):
        await control.handle(reader.id, "repos.publish", {"repo": "side", "branch": "main"})


async def test_rename_keeps_mirror_and_rejects_case_collisions(services, forge):
    from agent_dashboard.repos.models import RepoPatch
    from agent_dashboard.repos.service import RepoConflict

    bare, _ = forge
    repo = await add_repo(services, bare)
    repos = services.get("repos")
    mirror = repos.mirror(repo)
    git(mirror, "branch", "agents/worker/topic", "main")
    with pytest.raises(RepoConflict):
        await add_repo(services, bare, name="Forge")
    renamed = await repos.update(repo.id, RepoPatch(name="my-fork"))
    assert repos.mirror(renamed) == mirror
    assert git(mirror, "rev-parse", "agents/worker/topic") == git(bare, "rev-parse", "main")
    assert repos.list(repo.project_id)[0].name == "my-fork"


@pytest.mark.parametrize("role", ["upstream", "unclassified", "fork", "owned"])
async def test_delete_attention_and_protection_by_role(services, forge, monkeypatch, role):
    from agent_dashboard.repos.service import RepoConflict

    bare, work = forge
    git(work, "push", "origin", "main:topic", "main:release/1")
    repo = await add_repo(services, bare, protected=["release/*"])
    repos = services.get("repos")
    repo = repos._update(repo.id, url="git@example.org:team/forge.git", role=role)
    monkeypatch.setattr(repos, "remote", lambda repo: (str(bare), None))
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    control = services.get("control")
    attention = services.get("attention")
    args = {"repo": repo.name, "branch": "topic", "reason": "merged"}
    for branch in ("main", "release/1"):
        with pytest.raises(ControlError, match="protected"):
            await control.handle(ctl.id, "repos.delete_branch", {**args, "branch": branch})
    warn = role in ("upstream", "unclassified")
    if warn:
        with pytest.raises(ControlError, match="agent pushes|agents cannot push"):
            await control.handle(
                ctl.id, "repos.publish", {"repo": repo.name, "branch": "main", "target": "topic"}
            )
    assert not repos.requests(repo.project_id)
    assert not any(item.kind == "publish" for item in attention.list())

    result = await control.handle(ctl.id, "repos.delete_branch", args)
    req = repos.request(result["request"])
    assert req.status == "pending" and req.delete and req.role == role
    item = attention.get(req.attention)
    assert item.kind == "publish"
    assert ("WARNING" in item.summary) == warn
    assert "example.org/team/forge" in item.summary and "topic" in item.summary
    assert "merged" in item.summary
    with pytest.raises(RepoConflict, match="ordinary pushes"):
        await repos.approve(req.id, "route")
    assert git(bare, "rev-parse", "topic") == req.expected_sha
    assert (await repos.approve(req.id)).status == "published"
    assert not git(bare, "branch", "--list", "topic")
    assert not repos.get(repo.id).routes


async def test_new_protection_blocks_pending_deletion(services, forge):
    from agent_dashboard.repos.models import RepoPatch
    from agent_dashboard.repos.service import RepoConflict

    bare, work = forge
    git(work, "push", "origin", "main:topic")
    repo = await add_repo(services, bare, role="upstream")
    repos = services.get("repos")
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    req = await repos.request_publish(ctl, repo, "topic", "topic", False, "merged", delete=True)
    await repos.update(repo.id, RepoPatch(protected=["topic"]))
    with pytest.raises(RepoConflict, match="policy changed|protected"):
        await repos.approve(req.id)
    assert git(bare, "rev-parse", "topic") == req.expected_sha


async def test_delete_is_separate_and_updates_never_recreate_a_deleted_branch(services, forge):
    from agent_dashboard.repos.service import RepoConflict

    bare, work = forge
    git(work, "push", "origin", "main:topic")
    repo = await add_repo(services, bare)
    repos = services.get("repos")
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    control = services.get("control")
    args = {"repo": repo.name, "branch": "topic", "reason": "merged"}
    with pytest.raises(ControlError, match="protected"):
        await control.handle(ctl.id, "repos.delete_branch", {**args, "branch": "main"})
    req = await control.handle(ctl.id, "repos.delete_branch", args)
    assert git(bare, "rev-parse", "topic") == req["sha"]
    with pytest.raises(RepoConflict):
        await repos.approve(req["request"], "route")
    update = await repos.request_publish(ctl, repo, "main", "topic", False, "")
    done = await repos.approve(req["request"])
    assert done.delete and done.status == "published"
    assert (await repos.approve(update.id)).status == "failed"
    # The user who approved it sees that it failed, and why.
    [shown] = [i for i in services.get("attention").list() if i.kind == "error"]
    assert "topic failed after your approval: " in shown.summary
    assert shown.summary.endswith(repos.request(update.id).error)
    assert not git(bare, "branch", "--list", "topic")


async def test_route_is_exact_revocable_and_never_grants_force_or_recreation(services, forge):
    from agent_dashboard.repos.models import RepoPatch

    bare, work = forge
    repo = await add_repo(services, bare, role="fork")
    repos = services.get("repos")
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    other = add_agent(services, "other", capabilities=ctl.capabilities)

    async def ask(agent=ctl, source="main", target="topic", force=False):
        return await repos.request_publish(agent, repo, source, target, force, "why")

    first = await ask()
    assert (await repos.approve(first.id, "route")).status == "published"
    head = commit(work, "more")
    git(work, "push", "origin", "main")
    await repos.fetch(repo.id)
    for result in (
        await ask(other),
        await ask(source="topic"),
        await ask(target="other"),
        await ask(force=True),
    ):
        assert result.status == "pending"
    assert (await ask()).status == "published"
    assert git(bare, "rev-parse", "topic") == head
    git(work, "push", "origin", ":topic")
    await repos.fetch(repo.id)
    assert (await ask()).status == "pending"
    await repos.update(repo.id, RepoPatch(revoke_routes=True))
    assert not repos.get(repo.id).routes


async def test_a_push_to_an_unmarked_repo_asks_the_user_whose_it_is(services):
    from agent_dashboard.repos.models import Repo, RepoPatch
    from agent_dashboard.repos.service import RepoConflict
    from agent_dashboard.store import new_id

    repos, attention = services.get("repos"), services.get("attention")
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])

    def add(name):
        repo = Repo(
            id=new_id(), project_id=services.projects.default_id(), name=name,
            url=f"https://github.com/me/{name}.git", default_branch="main", status="ready",
        )  # fmt: skip
        return repos._save(repo, insert=True)

    def asked():
        return [i for i in attention.list() if i.kind == "role"]

    async def push(repo):
        await repos.request_publish(ctl, repo, "main", "topic", False, "")

    lib, tool = add("lib"), add("tool")
    for _ in range(2):  # asked once, however often the agent tries
        with pytest.raises(RepoConflict, match="now see this question with buttons in Attention"):
            await push(lib)
    [item] = asked()
    assert "github.com/me/lib" in item.summary and item.summary.endswith(f"[repo {lib.id}]")
    await repos.update(lib.id, RepoPatch(ci_project="up/lib"))
    assert asked()  # another setting is no answer
    await repos.update(lib.id, RepoPatch(role="owned"))
    assert not asked()
    texts = [m.body for m in services.get("messaging").messages() if m.sender == "user"]
    assert any("marked lib as owned: go on with the push" in t for t in texts)

    # Closing the question without an answer is an answer: it is not asked again.
    with pytest.raises(RepoConflict):
        await push(tool)
    attention.resolve(asked()[0].id)
    with pytest.raises(RepoConflict, match="asked before and left it open"):
        await push(tool)
    assert not asked()


async def test_upstream_and_changed_destination_block_writes(services, forge):
    from agent_dashboard.repos.models import RepoPatch
    from agent_dashboard.repos.service import RepoConflict

    bare, _ = forge
    repo = await add_repo(services, bare)
    repos = services.get("repos")
    ctl = add_agent(services, "ctl", capabilities=["repos.manage", "repos.publish"])
    req = await repos.request_publish(ctl, repo, "main", "topic", False, "")
    await repos.update(repo.id, RepoPatch(role="upstream"))
    with pytest.raises(RepoConflict):
        await repos.approve(req.id)
    with pytest.raises(RepoConflict):
        await repos.request_publish(ctl, repo, "main", "topic", False, "")
    assert not git(bare, "branch", "--list", "topic")


async def test_cli_shows_real_push_destination_and_rejects_mismatch(services, forge):
    from agent_dashboard.domain.graph import AgentOptions

    bare, _ = forge
    repos = services.get("repos")
    repo = await add_repo(services, bare)
    repos._update(repo.id, url="git@example.org:mine/lib.git", role="fork", ci_project="team/lib")
    for cross in (False, True):
        ctl = add_agent(
            services,
            f"ctl-{cross}",
            options=AgentOptions(cross_project=cross),
            capabilities=["repos.manage", "repos.pr", "repos.publish"],
        )
        await services.sessions.start_agent(ctl.id)
        code, out, err = await anet(services, ctl, "repo", "pr", "open", "--help")
        assert code == 0, err
        assert ("--target-project" in out) == cross
    code, out, err = await anet(services, ctl, "repo", "list")
    assert code == 0, err
    assert "push mine/lib | MR/PR team/lib | CI team/lib" in out and "WARNING" in out
    cmd = ["repo", "publish", repo.name, "main", "--to", "fix", "--project"]
    code, _, err = await anet(services, ctl, *cmd, "team/lib")
    assert code != 0 and "mine/lib" in err
    assert not repos.requests(repo.project_id)
    code, out, err = await anet(services, ctl, *cmd, "mine/lib")
    assert code == 0, err
    assert "mirror example.org/mine/lib:refs/heads/main -> forge example.org/mine/lib:fix" in out
    assert "NEW branch" in out
