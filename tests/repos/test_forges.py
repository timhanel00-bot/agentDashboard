"""Forge selection and the forge-neutral pieces of CI reading (no network)."""

import pytest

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
    assert gl.token_and_source() == (
        "glpat-entered",
        "dashboard token code.example.org (host default)",
    )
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

    monkeypatch.setattr(ci, "forge_for", lambda host, **_: Fake())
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
    from agent_dashboard.repos.forges.base import CiError  # noqa: PLC0415
    from agent_dashboard.repos.forges.gitlab import GitLab  # noqa: PLC0415

    for name in ("AGENT_DASHBOARD_GITLAB_TOKEN", "GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    _repo(client, "lib", "git@code.example.org:me/lib.git")

    def login(self):
        raise CiError("GitLab HTTP 403 for user", 403)

    monkeypatch.setattr(GitLab, "login", login)
    (status,) = client.get("/api/forges").json()
    assert status["host"] == "code.example.org" and status["repos"] == ["lib"]
    assert status["source"] is None and "no GitLab token" in status["problem"]
    answer = client.put("/api/forges/code.example.org/token", json={"token": "glpat-secret"})
    assert answer.status_code == 200 and "glpat-secret" not in answer.text
    status = answer.json()
    assert status["token_set"] and status["login"] is None
    assert status["source"] == "dashboard token code.example.org (host default)"
    assert "may not read its own user" in status["problem"]
    assert client.put("/api/forges/other.org/token", json={"token": "glpat-x"}).status_code == 404
    assert (
        client.put("/api/forges/code.example.org/token", json={"token": ""}).json()["token_set"]
        is False
    )


def _repo(client, name, url, project=None):
    from agent_dashboard.repos.models import Repo  # noqa: PLC0415
    from agent_dashboard.store import new_id  # noqa: PLC0415

    services = client.app.state.services
    repo = Repo(
        id=new_id(), project_id=project or services.projects.default_id(), name=name,
        url=url, default_branch="main", status="ready",
    )  # fmt: skip
    services.get("repos")._save(repo, insert=True)
    return repo


def test_named_tokens_serve_the_repos_they_are_given_and_the_rest_take_the_default(
    client, monkeypatch
):
    from agent_dashboard.repos.forges.github import GitHub  # noqa: PLC0415

    for name in ("AGENT_DASHBOARD_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(GitHub, "fallback_token", lambda self: ("ghp-from-cli", "GitHub CLI"))
    monkeypatch.setenv("GH_CONFIG_DIR", "/nonexistent")
    logins = {
        "ghp-bot-token": "the-bot",
        "ghp-mine-token": "me",
        "ghp-x-token": "x",
        "ghp-from-cli": "cli-user",
    }
    monkeypatch.setattr(GitHub, "login", lambda self: logins[self.token()])
    services = client.app.state.services
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    app = _repo(client, "app", "https://github.com/me/app.git")
    lib = _repo(client, "lib", "https://github.com/me/lib.git")
    _repo(client, "elsewhere", "https://github.com/me/elsewhere.git", other)
    _repo(client, "local", "/srv/git/local.git")

    # Nothing entered: every repo uses what the machine has.
    (status,) = client.get("/api/forges", params={"project": services.projects.default_id()}).json()
    assert status["repos"] == ["app", "lib"]  # the other project's repo and the local one: not here
    assert [(a["name"], a["source"], a["login"]) for a in status["access"]] == [
        ("app", "GitHub CLI", "cli-user"),
        ("lib", "GitHub CLI", "cli-user"),
    ]

    # The first token of a host becomes its default; a second one serves the repo given to it.
    status = client.post(
        "/api/forges/github.com/tokens", json={"label": "bot", "token": "ghp-bot-token"}
    ).json()
    (bot,) = status["tokens"]
    assert bot["default"] and bot["login"] == "the-bot" and "ghp-bot-token" not in str(status)
    status = client.post(
        "/api/forges/github.com/tokens",
        json={"label": "mine", "token": "ghp-mine-token", "repos": [lib.id]},
    ).json()
    mine = next(t for t in status["tokens"] if t["label"] == "mine")
    assert not mine["default"]
    access = {a["name"]: (a["token"], a["source"], a["login"]) for a in status["access"]}
    assert access["app"] == (None, "dashboard token bot (host default)", "the-bot")
    assert access["lib"] == (mine["id"], "dashboard token mine", "me")
    assert access["elsewhere"][2] == "the-bot"
    assert services.get("repos").get(lib.id).forge_token == mine["id"]

    # The forge clients a repo gets use the same token.
    from agent_dashboard.repos.forges import forge_for  # noqa: PLC0415

    assert forge_for("github.com", token_id=mine["id"]).token() == "ghp-mine-token"
    assert forge_for("github.com").token() == "ghp-bot-token"

    # A token of another host is refused for a repo; an unknown one too.
    gl = client.post(
        "/api/forges/github.com/tokens",
        json={"label": "x", "token": "ghp-x-token", "default": False},
    ).json()
    assert len(gl["tokens"]) == 3
    _repo(client, "gl", "https://gitlab.com/me/gl.git")
    gl_token = client.post(
        "/api/forges/gitlab.com/tokens", json={"label": "lab", "token": "glpat-lab-token"}
    ).json()["tokens"][0]["id"]
    assert client.patch(f"/api/repos/{app.id}", json={"forge_token": gl_token}).status_code == 400
    assert client.patch(f"/api/repos/{app.id}", json={"forge_token": "nope00"}).status_code == 400
    assert (
        client.patch(f"/api/repos/{app.id}", json={"forge_token": bot["id"]}).json()["forge_token"]
        == bot["id"]
    )

    # Another default, then the repo's own token goes away: its repos fall back to the default.
    status = client.patch(f"/api/forge-tokens/{mine['id']}", json={"default": True}).json()
    assert [t["label"] for t in status["tokens"] if t["default"]] == ["mine"]
    status = client.delete(f"/api/forge-tokens/{mine['id']}").json()
    assert services.get("repos").get(lib.id).forge_token is None
    assert {a["name"]: a["source"] for a in status["access"]}["lib"] == "GitHub CLI"
    assert client.delete(f"/api/forge-tokens/{mine['id']}").status_code == 404


GH_HOSTS = """github.com:
    git_protocol: ssh
    users:
        me:
        the-bot:
    user: me
"""


@pytest.fixture
def github_cli(monkeypatch, tmp_path):
    """A GitHub CLI logged in as ``me`` (active) and ``the-bot``."""
    from agent_dashboard.repos.forges import github  # noqa: PLC0415

    for name in github.TOKEN_ENV:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "gh").mkdir()
    (tmp_path / "gh" / "hosts.yml").write_text(GH_HOSTS)
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path / "gh"))
    monkeypatch.setattr(github.shutil, "which", lambda name: f"/usr/bin/{name}")
    logins = {"me": "gho-me-token", "the-bot": "gho-bot-token"}
    monkeypatch.setattr(
        GitHub, "_cli_token", lambda self, *more: logins.get(more[-1] if more else "me", "")
    )
    owners = {"gho-me-token": "me", "gho-bot-token": "the-bot", "ghp-stored-token": "stored"}
    monkeypatch.setattr(GitHub, "login", lambda self: owners[self.token()])
    return logins


def test_the_accounts_of_the_github_cli_can_be_chosen_without_entering_a_token(
    client, github_cli, monkeypatch
):
    app = _repo(client, "app", "https://github.com/me/app.git")
    _repo(client, "lib", "https://github.com/me/lib.git")

    found = client.get("/api/forges/github.com/accounts").json()
    assert found["accounts"] == ["me", "the-bot"]
    assert found["tokens"] == [] and found["default_login"] == "me"

    # The bot becomes the host's default; a repo with its own account keeps it.
    client.patch(f"/api/repos/{app.id}", json={"forge_account": "me"})
    answer = client.put("/api/forges/github.com/default", json={"account": "the-bot"})
    status = answer.json()
    assert status["default_account"] == status["login"] == "the-bot"
    assert {a["name"]: a["login"] for a in status["access"]} == {"app": "me", "lib": "the-bot"}
    assert "gho-" not in answer.text

    # An account is asked for once, however many repos act as it.
    for name in ("one", "two", "three"):
        more = _repo(client, name, f"https://github.com/me/{name}.git")
        client.patch(f"/api/repos/{more.id}", json={"forge_account": "the-bot"})
    asked = []
    who = GitHub.login
    monkeypatch.setattr(GitHub, "login", lambda self: asked.append(1) or who(self))
    (status,) = client.get("/api/forges").json()
    # me, the-bot, the default, and what the machine has without a default.
    assert len(status["access"]) == 5 and len(asked) == 4
    assert client.get("/api/forges/github.com/accounts").json()["default_login"] == "the-bot"

    # One default per host: a token takes the place of the account and the other way round.
    status = client.post(
        "/api/forges/github.com/tokens", json={"label": "stored", "token": "ghp-stored-token"}
    ).json()
    (token,) = status["tokens"]
    assert not token["default"] and status["login"] == "the-bot"  # the user's choice stays
    status = client.put("/api/forges/github.com/default", json={"token": token["id"]}).json()
    assert status["default_account"] is None and status["login"] == "stored"
    status = client.put("/api/forges/github.com/default", json={}).json()
    assert not status["token_set"] and status["login"] == "me"

    for body, code in (
        ({"account": "stranger"}, 400),
        ({"token": "nope00"}, 404),
        ({"token": token["id"], "account": "me"}, 400),
    ):
        assert client.put("/api/forges/github.com/default", json=body).status_code == code


def test_a_default_account_that_logged_out_is_not_replaced_by_another(
    client, github_cli, monkeypatch
):
    from agent_dashboard.repos.forges import CiError, forge_for  # noqa: PLC0415

    _repo(client, "app", "https://github.com/me/app.git")
    client.put("/api/forges/github.com/default", json={"account": "the-bot"})
    assert forge_for("github.com").token() == "gho-bot-token"
    del github_cli["the-bot"]
    with pytest.raises(CiError, match="no longer logged in to github.com as the-bot"):
        forge_for("github.com").token()
    (status,) = client.get("/api/forges").json()
    assert status["login"] is None and "the-bot" in status["problem"]


def test_a_host_being_typed_is_never_contacted(client, monkeypatch):
    from agent_dashboard.repos.forges.base import Http  # noqa: PLC0415

    monkeypatch.setenv("GITLAB_TOKEN", "glpat-environment")
    monkeypatch.setattr(Http, "request", lambda *a, **k: pytest.fail("the host was contacted"))
    found = client.get("/api/forges/git.example.or/accounts").json()
    assert found["accounts"] == found["tokens"] == [] and found["default_login"] is None


def test_an_older_token_file_reads_as_host_defaults(tmp_path):
    from agent_dashboard.repos.forges import tokens  # noqa: PLC0415

    (tmp_path / tokens.FILE).write_text('{"github.com": "ghp-old-token"}')
    store = tokens.TokenStore(tmp_path)
    (old,) = store.all()
    assert (old.host, old.default, old.token) == ("github.com", True, "ghp-old-token")
    assert store.by_id(old.id) is not None  # a stable id until the file is written again
    store.add("github.com", "second", "ghp-second-token")
    assert [t.label for t in store.all()] == ["github.com", "second"]
    assert store.get("github.com") == "ghp-old-token"


def test_git_over_https_asks_the_helper_for_the_repo_token(tmp_path):
    import subprocess  # noqa: PLC0415

    from agent_dashboard.repos import git  # noqa: PLC0415

    auth = git.HttpsToken("x-access-token", "ghp-repo-token")
    assert "ghp-repo-token" not in repr(auth)
    answer = subprocess.run(
        ["git", "-c", "credential.helper=", "-c", f"credential.helper={git.TOKEN_HELPER}",
         "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, check=True,
        env={**git.git_env(), "AGENTDASH_GIT_USER": auth.user, "AGENTDASH_GIT_TOKEN": auth.token},
    )  # fmt: skip
    assert "username=x-access-token" in answer.stdout
    assert "password=ghp-repo-token" in answer.stdout


def test_a_repo_is_given_its_token_and_ssh_key_when_added_or_in_its_settings(
    client, monkeypatch, tmp_path
):
    import subprocess  # noqa: PLC0415

    from agent_dashboard.repos import git  # noqa: PLC0415
    from agent_dashboard.repos.service import RepoService  # noqa: PLC0415

    clones = []

    async def clone(self, repo_id, protect_default):
        clones.append(repo_id)

    monkeypatch.setattr(RepoService, "_clone", clone)
    services = client.app.state.services
    repos = services.get("repos")
    project = services.projects.default_id()
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "bot@laptop",
         "-f", str(tmp_path / "bot")],
        check=True,
    )  # fmt: skip
    key = (tmp_path / "bot.pub").read_text().strip()
    assert client.get("/api/forge-tokens", params={"host": "github.com"}).json() == []

    # A new token entered with the repo: stored for the host, not its default, used by the repo.
    answer = client.post("/api/repos", json={
        "project_id": project, "url": "https://github.com/org/cfg.git",
        "new_token": {"label": "bot", "token": "ghp-bot-token"},
    })  # fmt: skip
    assert answer.status_code == 201 and "ghp-bot-token" not in answer.text
    cfg = answer.json()
    (bot,) = client.get("/api/forge-tokens", params={"host": "github.com"}).json()
    assert (bot["label"], bot["default"], cfg["forge_token"]) == ("bot", False, bot["id"])
    assert "ghp-bot-token" not in str(bot)
    url, auth = repos.remote(repos.get(cfg["id"]))
    assert url == "https://github.com/org/cfg.git"
    assert (auth.user, auth.token) == ("x-access-token", "ghp-bot-token")

    # An SSH URL keeps SSH: the token serves the API only, git logs in with the chosen key.
    two = client.post("/api/repos", json={
        "project_id": project, "url": "ssh://git@github.com/org/two.git",
        "forge_token": bot["id"], "ssh_key": key,
    }).json()  # fmt: skip
    assert (two["forge_token"], two["ssh_key"]) == (bot["id"], key)
    url, auth = repos.remote(repos.get(two["id"]))
    assert url == "ssh://git@github.com/org/two.git" and isinstance(auth, git.SshKey)
    assert auth.public_file.read_text().strip() == key
    assert oct(auth.public_file.stat().st_mode & 0o777) == "0o600"
    plain = client.post("/api/repos", json={
        "project_id": project, "url": "git@github.com:org/plain.git",
    }).json()  # fmt: skip
    assert repos.remote(repos.get(plain["id"])) == ("git@github.com:org/plain.git", None)

    # Refused, and nothing stored: both at once, a bad secret, a repo not on a forge, a name in
    # use, an SSH key for an https URL, a damaged key.
    refused = [
        {"url": "git@github.com:org/a.git", "forge_token": bot["id"],
         "new_token": {"label": "b", "token": "ghp-b-token"}},
        {"url": "git@github.com:org/b.git", "new_token": {"label": "short", "token": "x"}},
        {"url": "/srv/git/local.git", "new_token": {"label": "c", "token": "ghp-c-token"}},
        {"url": "git@github.com:org/cfg.git", "new_token": {"label": "d", "token": "ghp-d-token"}},
        {"url": "https://github.com/org/e.git", "ssh_key": key},
        {"url": "git@github.com:org/f.git", "ssh_key": "ssh-ed25519 not*base64"},
    ]  # fmt: skip
    for body in refused:
        answer = client.post("/api/repos", json={"project_id": project, **body})
        assert answer.status_code in (400, 409), body
    assert [t["label"] for t in client.get("/api/forge-tokens").json()] == ["bot"]

    # A failed SSH clone says that git logged in with this machine's keys, not the token.
    hint = repos._login_hint(repos.get(plain["id"]), "ERROR: Repository not found.")
    assert "never with a token" in hint and "first key the forge knows" in hint
    assert repos._login_hint(repos.get(plain["id"]), "timed out") == ""

    # In its settings: a failed repo that gets a key is cloned again with it.
    repos._update(plain["id"], status="error", error="clone failed: Repository not found")
    clones.clear()
    fixed = client.patch(f"/api/repos/{plain['id']}", json={"ssh_key": key}).json()
    assert fixed["status"] == "cloning" and fixed["error"] is None and fixed["ssh_key"] == key
    assert clones == [plain["id"]]

    # Another URL: a token of the same host stays, the SSH key goes when it is no longer SSH.
    moved = client.patch(
        f"/api/repos/{two['id']}", json={"url": "https://github.com/org/two.git"}
    ).json()
    assert (moved["url"], moved["forge_token"], moved["ssh_key"]) == (
        "https://github.com/org/two.git", bot["id"], None,
    )  # fmt: skip
    moved = client.patch(f"/api/repos/{two['id']}", json={"url": "git@gitlab.com:org/two.git"})
    assert moved.json()["forge_token"] is None
    assert client.patch(f"/api/repos/{two['id']}", json={"url": "-x"}).status_code == 400
    assert clones == [plain["id"]]  # a repo that is not failing is not cloned again


def test_ssh_keys_are_read_checked_and_pinned(tmp_path):
    import subprocess  # noqa: PLC0415

    from agent_dashboard.repos import sshkeys  # noqa: PLC0415

    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "bot@x", "-f", str(tmp_path / "k")],
        check=True,
    )
    line = (tmp_path / "k.pub").read_text()
    assert sshkeys.check_key("  " + line) == line.strip()
    printed = subprocess.run(
        ["ssh-keygen", "-l", "-f", str(tmp_path / "k.pub")], capture_output=True, text=True
    ).stdout.split()[1]
    assert sshkeys.fingerprint(line) == printed
    assert sshkeys.comment(line.strip()) == "bot@x"
    for bad in ("", "ssh-ed25519", "rsa AAAA", "ssh-ed25519 AA*A"):
        try:
            sshkeys.check_key(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    assert sshkeys.ssh_target("git@github.com:org/x.git") == ("git", "github.com", None)
    assert sshkeys.ssh_target("ssh://git@host.org:2222/x") == ("git", "host.org", 2222)
    for other in ("https://github.com/org/x", "/srv/x.git", "file:///srv/x.git"):
        assert sshkeys.ssh_target(other) is None
    path = sshkeys.key_file(tmp_path / "state", line)
    assert path.read_text().strip() == line.strip()
    command = sshkeys.ssh_command(path)
    assert "IdentitiesOnly=yes" in command and f"-i '{path}'" in command
    assert sshkeys.ssh_command(None) == "ssh -o BatchMode=yes"
