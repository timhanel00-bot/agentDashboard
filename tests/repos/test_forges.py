"""Forge selection and the forge-neutral pieces of CI reading (no network)."""

from agent_dashboard.repos.ci import forge_project
from agent_dashboard.repos.forges import forge_for, kind_of
from agent_dashboard.repos.forges.github import GitHub


def test_forge_by_host(monkeypatch):
    assert kind_of("github.com") == "github"
    assert kind_of("codebase.helmholtz.cloud") == "gitlab"
    monkeypatch.setenv("AGENT_DASHBOARD_GITHUB_HOSTS", "ghe.example.org")
    assert forge_for("ghe.example.org").change_mark == "#"
    assert forge_project("git@github.com:me/alpaka.git") == ("github.com", "me/alpaka")


def test_github_keeps_newest_run_per_workflow_and_only_the_forks_pulls(monkeypatch):
    runs = [
        {"id": 1, "workflow_id": "ci"},
        {"id": 3, "workflow_id": "ci"},
        {"id": 2, "workflow_id": "lint"},
    ]
    assert [r["id"] for r in GitHub._newest_per_workflow(runs)] == [3, 2]
    pulls = [
        {"number": 5, "head": {"repo": {"full_name": "me/alpaka"}}},
        {"number": 6, "head": {"repo": {"full_name": "other/alpaka"}}},
    ]
    gh = GitHub("github.com")
    monkeypatch.setattr(gh, "pages", lambda *a, **k: iter(pulls))
    assert gh.open_changes("up/alpaka", "me/alpaka") == [5]
    assert gh.open_changes("me/alpaka", "me/alpaka") == [6, 5]
