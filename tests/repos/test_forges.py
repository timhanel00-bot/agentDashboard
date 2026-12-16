"""Forge selection and the forge-neutral pieces of CI reading (no network)."""

from agent_dashboard.repos.ci import forge_project
from agent_dashboard.repos.forges import forge_for, kind_of
from agent_dashboard.repos.forges.github import GitHub


def test_forge_by_host(monkeypatch):
    assert kind_of("github.com") == "github"
    assert kind_of("code.example.org") == "gitlab"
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


def test_a_token_entered_in_the_dashboard_comes_first_and_stays_private(tmp_path, monkeypatch):
    from agent_dashboard.repos.forges import tokens  # noqa: PLC0415
    from agent_dashboard.repos.forges.base import CiError  # noqa: PLC0415
    from agent_dashboard.repos.forges.gitlab import GitLab  # noqa: PLC0415

    for name in ("AGENT_DASHBOARD_GITLAB_TOKEN", "GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    store = tokens.TokenStore(tmp_path)
    monkeypatch.setattr(tokens, "_store", store)
    gl = GitLab("code.example.org")
    import pytest  # noqa: PLC0415

    with pytest.raises(CiError, match="enters one in the dashboard"):
        gl.token_and_source()
    monkeypatch.setenv("GITLAB_TOKEN", "from-the-env")
    assert gl.token_and_source() == ("from-the-env", "environment (GITLAB_TOKEN)")
    store.set("Code.Example.org", "glpat-entered")
    assert gl.token_and_source() == ("glpat-entered", "dashboard")
    assert (tmp_path / tokens.FILE).stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        store.set("code.example.org", "has a space")
    store.set("code.example.org", "")
    assert gl.token_and_source()[1] == "environment (GITLAB_TOKEN)"


def test_ci_reads_changes_in_the_change_project_and_branches_in_the_ci_project(
    tmp_path, monkeypatch
):
    from agent_dashboard.repos import ci  # noqa: PLC0415

    seen = []

    class Fake:
        kind, change_mark = "gitlab", "!"

        def open_changes(self, project, own):
            seen.append(("open", project, own))
            return [3]

        def change(self, project, number):
            seen.append(("change", project, number))
            return {}, []

        def branch(self, project, branch):
            seen.append(("branch", project, branch))
            return {}, []

    monkeypatch.setattr(ci, "forge_for", lambda host: Fake())
    url = "git@code.example.org:me/lib.git"
    ci.failed_jobs(url, tmp_path, None, None, "up/lib", "master", "me/lib")
    assert seen == [
        ("open", "me/lib", "me/lib"),
        ("branch", "up/lib", "master"),
        ("change", "me/lib", 3),
    ]
    seen.clear()
    ci.failed_jobs(url, tmp_path, 5, None, "up/lib", "master")
    assert seen == [("change", "up/lib", 5)]


def test_forge_settings_show_the_source_and_never_the_token(client, monkeypatch):
    from agent_dashboard.repos import feature  # noqa: PLC0415
    from agent_dashboard.repos.forges.base import CiError  # noqa: PLC0415
    from agent_dashboard.repos.models import Repo  # noqa: PLC0415
    from agent_dashboard.store import new_id  # noqa: PLC0415

    for name in ("AGENT_DASHBOARD_GITLAB_TOKEN", "GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    services = client.app.state.services
    services.get("repos")._save(
        Repo(
            id=new_id(), project_id=services.projects.default_id(), name="lib",
            url="git@code.example.org:me/lib.git", default_branch="dev", status="ready",
        ),
        insert=True,
    )  # fmt: skip

    class Forge:
        kind = "gitlab"

        def __init__(self, host):
            self.host = host

        def token_and_source(self):
            from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

            if tokens.stored(self.host):
                return "x", "dashboard"
            raise CiError("no GitLab token for code.example.org")

        def login(self):
            raise CiError("GitLab HTTP 403 for user", 403)

    monkeypatch.setattr(feature, "forge_for", Forge)
    (status,) = client.get("/api/forges").json()
    assert status["host"] == "code.example.org" and status["repos"] == ["lib"]
    assert status["source"] is None and "no GitLab token" in status["problem"]
    answer = client.put("/api/forges/code.example.org/token", json={"token": "glpat-secret"})
    assert answer.status_code == 200 and "glpat-secret" not in answer.text
    status = answer.json()
    assert status["token_set"] and status["source"] == "dashboard" and status["login"] is None
    assert "may not read its own user" in status["problem"]
    assert client.put("/api/forges/other.org/token", json={"token": "glpat-x"}).status_code == 404
    assert (
        client.put("/api/forges/code.example.org/token", json={"token": ""}).json()["token_set"]
        is False
    )
