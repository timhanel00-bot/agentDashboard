"""Local development: workspace scan and risk check, local checkout matching, branch export."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException
from tests.repos.test_repos import add_repo, commit, forge, git  # noqa: F401 - fixture

from agent_dashboard.localdev import feature, local
from agent_dashboard.repos.models import RepoPatch
from agent_dashboard.testing import add_agent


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


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """Terminal windows that were opened: title and what the window runs."""
    opened = []

    async def open_terminal(title, failure, *command):
        opened.append((title, command))

    monkeypatch.setattr(feature, "open_command_terminal", open_terminal)
    return opened


def test_a_local_terminal_opens_in_the_agents_workspace(app, client, windows, monkeypatch):
    services = app.state.services
    agent = add_agent(services, "worker")
    path = f"/api/agents/{agent.id}/open-local-terminal"
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    folder = Path(client.get(f"/api/agents/{agent.id}/workspace").json()["workspace"])
    folder.mkdir(parents=True, exist_ok=True)
    assert client.post(path, json={}).json() == {"folder": str(folder)}
    title, command = windows.pop()
    assert title == "worker (local)"
    # The user's own shell, in that folder; its last command failing is no error of the window.
    monkeypatch.setenv("SHELL", "/bin/sh")
    done = subprocess.run(command, input="pwd -P\nfalse\n", capture_output=True, text=True)
    assert (done.returncode, done.stdout.strip()) == (0, str(folder.resolve()))

    # Git settings that start programs need the user's word first.
    (folder / "repo" / ".git").mkdir(parents=True)
    (folder / "repo" / ".git" / "config").write_text("[core]\n\tfsmonitor = /tmp/evil\n")
    refused = client.post(path, json={})
    assert refused.status_code == 409 and "start a program" in refused.text and not windows
    assert client.post(path, json={"path": "repo", "force": True}).json()["folder"].endswith("repo")
    assert client.post(path, json={"path": "../..", "force": True}).status_code == 400


async def test_a_local_terminal_opens_in_the_checkout(services, forge, windows):  # noqa: F811
    bare, work = forge
    repo = await add_repo(services, bare)
    await services.get("repos").update(repo.id, RepoPatch(local_path=str(work)))
    assert (await feature.open_repo(repo.id, services)).folder == str(work)
    assert windows[0][0] == repo.name and windows[0][1][-1] == str(work)
