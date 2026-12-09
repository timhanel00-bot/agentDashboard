"""Local development: workspace scan and risk check, local checkout matching, branch export."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from tests.repos.test_repos import add_repo, commit, forge, git  # noqa: F401 - fixture

from agent_dashboard.localdev import feature, local
from agent_dashboard.repos.models import RepoPatch


def test_workspace_scan_flags_agent_git_settings(tmp_path):
    ws = tmp_path / "ws"
    (ws / "proj" / ".git" / "hooks").mkdir(parents=True)
    (ws / "proj" / ".git" / "HEAD").write_text("ref: refs/heads/fix\n")
    (ws / "proj" / ".git" / "config").write_text("[core]\n\tfsmonitor = /tmp/evil\n")
    (ws / "proj" / ".git" / "hooks" / "pre-commit.sample").write_text("")
    (ws / "clean" / ".git").mkdir(parents=True)
    (ws / "clean" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (ws / "clean" / ".git" / "config").write_text('[remote "origin"]\n\turl = /x\n')
    repos = {r["path"]: r for r in local.workspace_repos(ws)}
    assert repos["proj"]["branch"] == "fix"
    assert repos["proj"]["risks"] == [".git/config: fsmonitor = /tmp/evil"]
    assert repos["clean"]["risks"] == []
    with pytest.raises(ValueError):
        local.inside(ws, "../ws")


def test_default_name_and_url_matching():
    assert feature.default_name("agents/bob/fix/ci") == "fix/ci"
    assert feature.default_name("main") == "main"
    assert local.normalise("git@Host.org:a/b.git") == local.normalise("https://host.org/a/b")


async def test_export_fast_forward_only(services, forge, tmp_path, monkeypatch):  # noqa: F811
    bare, work = forge
    repo = await add_repo(services, bare)
    mirror = services.get("repos").mirror(repo)
    mine = tmp_path / "mine"
    git(tmp_path, "clone", "-q", str(bare), str(mine))
    monkeypatch.setenv("AGENT_DASHBOARD_LOCAL_ROOTS", str(tmp_path))
    # The only checkout of this exact URL is found and remembered.
    git(work, "checkout", "-q", "-b", "fix")
    sha = commit(work, "fix.txt")
    git(work, "push", "-q", str(mirror), "fix:refs/heads/agents/bob/fix")

    body = feature.ExportBody(branch="agents/bob/fix")
    with pytest.raises(HTTPException):  # upstream-work is a second exact match
        await feature.export_branch(repo.id, body, services)
    await services.get("repos").update(repo.id, RepoPatch(local_path=str(mine)))
    done = await feature.export_branch(repo.id, body, services)
    assert (done.branch, done.sha) == ("fix", sha)
    assert git(mine, "rev-parse", "refs/heads/fix") == sha

    # A diverged local branch is not overwritten without force.
    git(mine, "checkout", "-q", "-b", "other", "main")
    git(mine, "branch", "-f", "fix", "main")
    commit(mine, "local.txt")
    git(mine, "branch", "-f", "fix", "HEAD")
    with pytest.raises(HTTPException) as err:
        await feature.export_branch(repo.id, body, services)
    assert "force" in err.value.detail
    forced = feature.ExportBody(branch="agents/bob/fix", force=True)
    await feature.export_branch(repo.id, forced, services)
    assert git(mine, "rev-parse", "refs/heads/fix") == sha
