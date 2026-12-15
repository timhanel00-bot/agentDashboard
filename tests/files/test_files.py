"""Embeds against FakeRuntime: copy, link, groups and late joiners, policy, uploads, removal."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agent_dashboard.files import policy
from agent_dashboard.testing import create_agent, shared_root, wait_until


@pytest.fixture
def host(tmp_path, monkeypatch) -> Path:
    """An allowed root with some content, and a secret outside it."""
    root = tmp_path / "hostroot"
    (root / "project" / "sub").mkdir(parents=True)
    (root / "project" / "a.txt").write_text("alpha")
    (root / "project" / "sub" / "b.txt").write_text("beta")
    (root / "single.txt").write_text("single")
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("SECRET")
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(root))
    return root


def workspace(client, agent_id: str) -> Path:
    fake = client.app.state.services.runtimes.get("fake")
    node = client.app.state.services.graph.get_agent(agent_id)
    return fake.workspace_dir(node)


def started_agent(client, name="a", **fields) -> dict:
    agent = create_agent(client, name, **fields)
    assert client.post(f"/api/agents/{agent['id']}/start").status_code == 200
    return agent


def embed(client, target: str, kind="agents", **body):
    return client.post(f"/api/{kind}/{target}/embeds", json=body)


# ---------------------------------------------------------------------- copy and link


def test_copy_folder_into_started_agent(client, host):
    agent = started_agent(client)
    r = embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["mode"] == "copy" and data["files"] == 2
    [placement] = data["placements"]
    assert placement["status"] == "placed"
    target = Path(placement["target_path"])
    assert (target / "sub" / "b.txt").read_text() == "beta"
    assert target.is_relative_to(workspace(client, agent["id"]) / "embedded")
    # A snapshot: later changes on the host do not reach the copy.
    (host / "project" / "a.txt").write_text("changed")
    assert (target / "a.txt").read_text() == "alpha"
    listed = client.get(f"/api/agents/{agent['id']}/embeds").json()
    assert [e["id"] for e in listed] == [data["id"]]


def test_embed_before_first_start_is_pending_then_placed(client, host):
    agent = create_agent(client)
    r = embed(client, agent["id"], source_kind="path", source=str(host / "single.txt"))
    assert r.json()["placements"][0]["status"] == "pending"
    client.post(f"/api/agents/{agent['id']}/start")
    [e] = client.get(f"/api/agents/{agent['id']}/embeds").json()
    assert e["placements"][0]["status"] == "placed"
    assert Path(e["placements"][0]["target_path"]).read_text() == "single"


def test_link_points_at_resolved_host_path(client, host):
    agent = started_agent(client)
    r = embed(client, agent["id"], source_kind="path", source=str(host / "project"), mode="link")
    assert r.status_code == 201, r.text
    target = Path(r.json()["placements"][0]["target_path"])
    assert target.is_symlink() and target.resolve() == (host / "project").resolve()
    # Links live in the host-owned shared folder, never in the agent's workspace.
    shared = shared_root(client.app.state.services)
    assert target.parent == shared / "links"
    assert "read_only" not in r.json()


def test_links_are_always_read_only(client, host):
    """There is no read-write link: the option is gone from the API (PLAN.md 7.1)."""
    agent = started_agent(client)
    body = dict(source_kind="path", source=str(host / "project"), mode="link", read_only=False)
    preview = client.post("/api/embeds/preview", json={"target": agent["id"], **body}).json()
    assert preview["consequences"] == []
    r = embed(client, agent["id"], **body)
    assert r.status_code == 201 and "read_only" not in r.json()
    schema = client.get("/api/openapi.json").json()["components"]["schemas"]
    assert "read_only" not in schema["EmbedCreate"]["properties"]
    assert "read_only" not in schema["Embed"]["properties"]


def test_terok_link_consequences_listed(client, host):
    """A link for a terok agent states the project-wide mount and the foreign project."""
    services = client.app.state.services
    from agent_dashboard.domain.graph import AgentNode
    from agent_dashboard.store import new_id

    node = AgentNode(id=new_id(), name="t", runtime="terok", runtime_options={"project": "p1"})
    services.graph.mutate(lambda s: s.add_node(node))
    preview = client.post(
        "/api/embeds/preview",
        json={"target": node.id, "source_kind": "path", "source": str(host), "mode": "link"},
    ).json()
    ids = [c["id"] for c in preview["consequences"]]
    assert ids == ["terok-project-mount:p1", "terok-foreign-project:p1"]


def test_duplicate_name_refused(client, host):
    agent = started_agent(client)
    assert embed(client, agent["id"], source_kind="path", source=str(host / "project")).is_success
    r = embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    assert r.status_code == 409


def test_copy_excluded_from_git(client, host):
    agent = started_agent(client)
    ws = workspace(client, agent["id"])
    (ws / ".git" / "info").mkdir(parents=True)
    (ws / ".git" / "info" / "exclude").write_text("# existing")
    embed(client, agent["id"], source_kind="path", source=str(host / "single.txt"))
    embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    lines = (ws / ".git" / "info" / "exclude").read_text().splitlines()
    assert lines == ["# existing", "/embedded/"]


def test_git_exclude_symlink_not_followed(client, host, tmp_path):
    agent = started_agent(client)
    ws = workspace(client, agent["id"])
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (ws / ".git" / "info").mkdir(parents=True)
    (ws / ".git" / "info" / "exclude").symlink_to(victim)
    embed(client, agent["id"], source_kind="path", source=str(host / "single.txt"))
    assert victim.read_text() == "keep"


# ---------------------------------------------------------------------- groups


def make_group(client, a: str, b: str) -> str:
    r = client.post(f"/api/nodes/{a}/stack", json={"target": b})
    assert r.status_code == 200, r.text
    return r.json()["group"]


def test_group_embed_applies_to_members_and_late_joiners(client, host):
    a = started_agent(client, "a")
    b = started_agent(client, "b")
    group = make_group(client, a["id"], b["id"])
    r = embed(client, group, kind="groups", source_kind="path", source=str(host / "project"))
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["target_kind"] == "group"
    assert {p["agent"] for p in data["placements"]} == {a["id"], b["id"]}
    assert all(p["status"] == "placed" for p in data["placements"])

    # A late joiner, never started: pending until start, then placed.
    c = create_agent(client, "c")
    assert client.post(f"/api/nodes/{c['id']}/move", json={"parent": group}).status_code == 200
    [e] = client.get(f"/api/agents/{c['id']}/embeds").json()
    assert e["inherited_from"] == group
    assert e["placements"][0]["status"] == "pending"
    client.post(f"/api/agents/{c['id']}/start")
    [e] = client.get(f"/api/agents/{c['id']}/embeds").json()
    assert e["placements"][0]["status"] == "placed"
    assert (Path(e["placements"][0]["target_path"]) / "a.txt").read_text() == "alpha"

    # A started late joiner gets the copy right away.
    d = started_agent(client, "d")
    client.post(f"/api/nodes/{d['id']}/move", json={"parent": group})

    def placed():
        [item] = client.get(f"/api/agents/{d['id']}/embeds").json()
        return item if [p["status"] for p in item["placements"]] == ["placed"] else None

    e = wait_until(placed)  # the copy runs in a worker thread

    # Leaving the group removes the group's embed from the workspace.
    target = Path(e["placements"][0]["target_path"])
    client.post(f"/api/nodes/{d['id']}/move", json={"parent": None})
    assert client.get(f"/api/agents/{d['id']}/embeds").json() == []
    wait_until(lambda: not target.exists())


def test_group_embed_cannot_be_removed_from_member(client, host):
    a = started_agent(client, "a")
    b = started_agent(client, "b")
    group = make_group(client, a["id"], b["id"])
    eid = embed(client, group, kind="groups", source_kind="path", source=str(host)).json()["id"]
    assert client.delete(f"/api/agents/{a['id']}/embeds/{eid}").status_code == 400
    assert client.delete(f"/api/groups/{group}/embeds/{eid}").status_code == 204
    assert client.get(f"/api/groups/{group}/embeds").json() == []


# ---------------------------------------------------------------------- removal


def test_remove_deletes_copy_and_stage(client, host):
    agent = started_agent(client)
    data = embed(client, agent["id"], source_kind="path", source=str(host / "project")).json()
    target = Path(data["placements"][0]["target_path"])
    uploads = client.app.state.services.config.uploads_dir
    assert any(uploads.iterdir())
    assert client.delete(f"/api/agents/{agent['id']}/embeds/{data['id']}").status_code == 204
    assert not target.exists()
    assert not any(uploads.iterdir())
    assert (host / "project" / "a.txt").exists()


def test_remove_link_keeps_original(client, host):
    agent = started_agent(client)
    data = embed(
        client, agent["id"], source_kind="path", source=str(host / "project"), mode="link"
    ).json()
    client.delete(f"/api/agents/{agent['id']}/embeds/{data['id']}")
    assert not Path(data["placements"][0]["target_path"]).is_symlink()
    assert (host / "project" / "sub" / "b.txt").read_text() == "beta"


def test_deleting_agent_drops_its_embeds(client, host):
    agent = started_agent(client)
    embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    client.delete(f"/api/nodes/{agent['id']}")
    store = client.app.state.services.store
    assert store.query("SELECT * FROM embeds") == []
    assert store.query("SELECT * FROM embed_placements") == []


# ---------------------------------------------------------------------- path policy


def test_traversal_and_outside_paths_refused(client, host, tmp_path):
    agent = started_agent(client)
    for source in (
        str(host / ".." / "secret"),
        str(tmp_path / "secret" / "key"),
        "relative/path",
        str(host / "missing"),
        "/etc/passwd",
    ):
        r = embed(client, agent["id"], source_kind="path", source=source)
        assert r.status_code == 403, (source, r.text)
        r = client.get("/api/fs", params={"path": source})
        assert r.status_code == 403, (source, r.text)


def test_symlink_to_outside_refused(client, host, tmp_path):
    agent = started_agent(client)
    (host / "escape").symlink_to(tmp_path / "secret")
    r = embed(client, agent["id"], source_kind="path", source=str(host / "escape"), mode="link")
    assert r.status_code == 403
    listing = client.get("/api/fs", params={"path": str(host)}).json()
    assert "escape" not in [e["name"] for e in listing["entries"]]


def test_symlink_inside_copied_tree_leaving_it_refuses_copy(client, host, tmp_path):
    agent = started_agent(client)
    (host / "project" / "leak").symlink_to(tmp_path / "secret" / "key")
    r = embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    assert r.status_code == 403
    assert "leaves the copied folder" in r.text
    assert not any(client.app.state.services.config.uploads_dir.iterdir())


def test_symlink_inside_tree_copied_as_file_and_fifo_skipped(client, host):
    agent = started_agent(client)
    (host / "project" / "alias").symlink_to(host / "project" / "a.txt")
    os.mkfifo(host / "project" / "pipe")
    r = embed(client, agent["id"], source_kind="path", source=str(host / "project"))
    assert r.status_code == 201, r.text
    target = Path(r.json()["placements"][0]["target_path"])
    assert (target / "alias").read_text() == "alpha" and not (target / "alias").is_symlink()
    assert not (target / "pipe").exists()
    assert r.json()["skipped"] == ["project/pipe"]


def test_denied_location_inside_root(client, tmp_path, monkeypatch):
    home = tmp_path / "home2"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id").write_text("key")
    (home / "work").mkdir()
    (home / "work" / "ssh").symlink_to(home / ".ssh")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("AGENT_DASHBOARD_FS_ROOTS", raising=False)
    pol = policy.PathPolicy.from_env(client.app.state.services.config)
    with pytest.raises(policy.PathRefused):
        pol.check(home / ".ssh" / "id")
    with pytest.raises(policy.PathRefused):
        pol.check(home / "work" / "ssh")
    assert pol.check(home / "work") == (home / "work").resolve()
    for credentials in (".claude", ".codex", ".local/share/opencode", ".config/opencode", ".vibe"):
        (home / credentials).mkdir(parents=True)
        with pytest.raises(policy.PathRefused):
            pol.check(home / credentials)


def test_state_dir_refused(client, host, monkeypatch):
    services = client.app.state.services
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(services.config.state_dir.parent))
    pol = policy.PathPolicy.from_env(services.config)
    with pytest.raises(policy.PathRefused):
        pol.check(services.config.db_path)


def test_copy_limits(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for i in range(5):
        (src / f"f{i}").write_bytes(b"x" * 100)
    with pytest.raises(policy.LimitExceeded):
        policy.snapshot_tree(src, tmp_path / "out1" / "src", max_files=3)
    with pytest.raises(policy.LimitExceeded):
        policy.snapshot_tree(src, tmp_path / "out2" / "src", max_bytes=250)
    report = policy.snapshot_tree(src, tmp_path / "out3" / "src")
    assert report.files == 5 and report.bytes == 500


def test_fs_listing(client, host):
    (host / "repo" / ".git").mkdir(parents=True)
    (host / ".hidden").write_text("h")
    listing = client.get("/api/fs", params={"path": str(host)}).json()
    names = {e["name"]: e for e in listing["entries"]}
    assert set(names) == {"project", "repo", "single.txt"}
    assert names["repo"]["is_repo"] and names["project"]["kind"] == "dir"
    assert listing["parent"] is None  # the root's parent is outside the roots
    hidden = client.get("/api/fs", params={"path": str(host), "hidden": True}).json()
    assert ".hidden" in [e["name"] for e in hidden["entries"]]
    sub = client.get("/api/fs", params={"path": str(host / "project")}).json()
    assert sub["parent"] == str(host.resolve())
    default = client.get("/api/fs").json()
    assert default["path"] == str(host.resolve())


# ---------------------------------------------------------------------- uploads


def upload(client, items: list[tuple[str, bytes]]):
    files = [("files", (Path(p).name, content)) for p, content in items]
    data = {"paths": [p for p, _ in items]}
    return client.post("/api/uploads", files=files, data=data)


def test_upload_folder_and_embed(client):
    agent = started_agent(client)
    r = upload(
        client, [("drop/a.txt", b"A"), ("drop/sub/b.sh", b"#!/bin/sh\necho hi"), ("x.md", b"x")]
    )
    assert r.status_code == 201, r.text
    infos = {u["name"]: u for u in r.json()}
    assert infos["drop"]["is_dir"] and infos["drop"]["files"] == 2
    assert not infos["x.md"]["is_dir"]
    e = embed(client, agent["id"], source_kind="upload", source=infos["drop"]["id"]).json()
    target = Path(e["placements"][0]["target_path"])
    script = target / "sub" / "b.sh"
    assert script.read_text().startswith("#!")
    assert not os.stat(script).st_mode & 0o111  # never executable
    # The upload was consumed.
    r = embed(client, agent["id"], source_kind="upload", source=infos["drop"]["id"])
    assert r.status_code == 404
    # Uploads cannot be linked.
    r = embed(client, agent["id"], source_kind="upload", source=infos["x.md"]["id"], mode="link")
    assert r.status_code == 400


@pytest.mark.parametrize(
    "path", ["../evil", "/abs/evil", "a/../../evil", "a/./b", "bad\x01name", "a\\..\\b"]
)
def test_upload_unsafe_names(client, path):
    r = upload(client, [(path, b"x")])
    assert r.status_code == 403, (path, r.text)
    assert not any(client.app.state.services.config.uploads_dir.iterdir())


def test_upload_limits(client, monkeypatch):
    monkeypatch.setattr(policy, "UPLOAD_MAX_FILE_BYTES", 10)
    r = upload(client, [("big.bin", b"x" * 11)])
    assert r.status_code == 413
    monkeypatch.setattr(policy, "UPLOAD_MAX_FILES", 2)
    r = upload(client, [("a", b"1"), ("b", b"2"), ("c", b"3")])
    assert r.status_code == 413
    monkeypatch.setattr(policy, "UPLOAD_MAX_REQUEST_BYTES", 100)
    r = upload(client, [("a", b"x" * 200)])
    assert r.status_code == 413
    assert not any(client.app.state.services.config.uploads_dir.iterdir())


def test_upload_duplicate_refused(client):
    r = upload(client, [("d/a", b"1"), ("d/a", b"2")])
    assert r.status_code == 403


def test_sweep_unused_uploads(client):
    [info] = upload(client, [("a.txt", b"1")]).json()
    service = client.app.state.services.get("embeds")
    assert service.sweep_uploads(max_age_s=3600) == 0
    assert service.sweep_uploads(max_age_s=-1) == 1
    assert client.get("/api/agents/x/embeds").status_code == 404
    assert not (client.app.state.services.config.uploads_dir / info["id"]).exists()


# ---------------------------------------------------------------------- repositories


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_repo_clone_and_link(client, host):
    repo = host / "repo"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    (repo / "f.txt").write_text("tracked")
    (repo / "untracked.txt").write_text("u")
    git("add", "f.txt", cwd=repo)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", cwd=repo)
    agent = started_agent(client)
    r = embed(client, agent["id"], source_kind="repo", source=str(repo), mode="clone")
    assert r.status_code == 201, r.text
    target = Path(r.json()["placements"][0]["target_path"])
    assert (target / "f.txt").read_text() == "tracked"
    assert (target / ".git").is_dir()
    assert not (target / "untracked.txt").exists()
    b = started_agent(client, "b")
    r = embed(client, b["id"], source_kind="repo", source=str(repo), mode="link")
    assert Path(r.json()["placements"][0]["target_path"]).resolve() == repo.resolve()
    r = embed(client, b["id"], source_kind="repo", source=str(host / "project"), mode="clone")
    assert r.status_code == 400


def test_terok_link_passes_second_confirmation(client, host):
    """With both confirmations the runtime receives ``confirm_project`` (WP-B's keyword)."""
    from agent_dashboard.domain.graph import AgentNode
    from agent_dashboard.runtime.base import EmbedResult
    from agent_dashboard.runtime.fake import FakeRuntime
    from agent_dashboard.store import new_id

    calls = []

    class LinkRuntime(FakeRuntime):
        name = "terok"
        owned_projects: set[str] = set()

        def link_preview(self, agent, source):
            return {"project": "p2", "owned": False, "warning": "changes project p2"}

        async def embed(self, agent, source, mode, *, confirm_project=None):
            calls.append(confirm_project)
            return EmbedResult(target_path="/mnt/x")

    services = client.app.state.services
    services.runtimes.register(LinkRuntime(services.config))
    node = AgentNode(id=new_id(), name="t", runtime="terok", runtime_ref="ref")
    services.graph.mutate(lambda s: s.add_node(node))
    body = dict(source_kind="path", source=str(host / "project"), mode="link")
    r = embed(client, node.id, **body, confirm=["terok-project-mount:p2"])
    assert r.status_code == 409
    assert [c["id"] for c in r.json()["detail"]["consequences"]] == ["terok-foreign-project:p2"]
    assert r.json()["detail"]["consequences"][0]["text"]
    r = embed(
        client,
        node.id,
        **body,
        confirm=["terok-project-mount:p2", "terok-foreign-project:p2"],
    )
    assert r.status_code == 201, r.text
    assert calls == ["p2"]
    assert r.json()["placements"][0]["target_path"] == "/mnt/x"
