"""Backup and restore: what is in a file, and that a restore brings it back."""

import os
import tarfile
import zipfile
from io import BytesIO

import pytest

from agent_dashboard.backup import trees
from agent_dashboard.backup.trees import BadArchive
from agent_dashboard.store.backup import backup_tables
from agent_dashboard.testing import agent_text, create_agent, run_turn, wait_until

ALL = {"graph": True, "chats": True, "messages": True, "workspaces": True}


def test_every_table_is_in_the_backup_or_left_out_on_purpose(services):
    rows = services.store.query("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {r["name"] for r in rows if not r["name"].startswith("sqlite_")}
    known = backup_tables()
    declared = {*known.project, *known.general, *known.excluded}
    assert tables - {"schema_migrations"} == declared


# ---------------------------------------------------------------------- helpers


def _job(client):
    def finished():
        job = client.get("/api/backups/job").json()
        return job if job["state"] != "running" else None

    return wait_until(finished, 20)


def _export(client, project=None, **sections):
    body = {"project": project, "sections": sections}
    response = client.post("/api/backups/export", json=body)
    assert response.status_code == 202, response.text
    job = _job(client)
    assert job["state"] == "done", job["error"]
    return job["path"]


def _import(client, path, project=None, **sections):
    body = {"path": path, "project": project, "sections": sections or ALL}
    response = client.post("/api/backups/import", json=body)
    assert response.status_code == 202, response.text
    job = _job(client)
    assert job["state"] == "done", job["error"]
    return job


def _project(client):
    return client.get("/api/projects").json()[0]["id"]


def _node(client, node_id):
    return client.get(f"/api/nodes/{node_id}").json()


def _workspace(app, agent_id):
    services = app.state.services
    return services.runtimes.get("fake").workspace_dir(services.graph.get_agent(agent_id))


def _start(client, agent_id):
    response = client.post(f"/api/agents/{agent_id}/start")
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------- restore


def test_restore_brings_a_project_back(app, client):
    project = _project(client)
    agent = create_agent(client, "writer", role_instructions="write")["id"]
    _start(client, agent)
    run_turn(client, agent, "hello there")
    workspace = _workspace(app, agent)
    (workspace / "src").mkdir()
    (workspace / "src" / "main.py").write_text("print(1)")
    (workspace / "run.sh").write_text("#!/bin/sh\n")
    (workspace / "run.sh").chmod(0o755)
    (workspace / "link").symlink_to("/etc/passwd")
    (workspace / ".terok-compute").mkdir()
    (workspace / ".terok-compute" / "client.json").write_text("credentials")
    session = _node(client, agent)["session_id"]
    path = _export(client, project, **ALL)

    assert os.stat(path).st_mode & 0o777 == 0o600
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        with archive.open(f"projects/{project}/workspaces/{agent}.tar") as raw:
            entries = tarfile.open(fileobj=raw, mode="r|").getnames()
    assert not any(".terok-compute" in name for name in [*names, *entries])
    assert entries == ["link", "run.sh", "src", "src/main.py"] or set(entries) == {
        "link",
        "run.sh",
        "src",
        "src/main.py",
    }

    # Everything changes afterwards.
    run_turn(client, agent, "something later")
    (workspace / "src" / "main.py").write_text("broken")
    (workspace / "new.txt").write_text("new")
    later = create_agent(client, "later")["id"]
    client.patch(f"/api/nodes/{agent}", json={"name": "renamed"})

    job = _import(client, path, project)
    node = _node(client, agent)
    assert node["name"] == "writer"
    assert node["state"] == "stopped"
    assert node["session_id"] == session
    assert client.get(f"/api/nodes/{later}").status_code == 404
    transcript = client.get(f"/api/agents/{agent}/transcript").json()
    prompts = [r["data"]["text"] for r in transcript if r["kind"] == "user_message"]
    assert prompts == ["hello there"]
    assert (workspace / "src" / "main.py").read_text() == "print(1)"
    assert os.access(workspace / "run.sh", os.X_OK)
    assert os.readlink(workspace / "link") == "/etc/passwd"
    assert not (workspace / "new.txt").exists()
    assert (workspace / ".terok-compute" / "client.json").read_text() == "credentials"
    assert not [p for p in workspace.iterdir() if p.name.startswith(trees.TEMP_PREFIX)]

    # The state before the restore can be restored too.
    assert job["safety_backup"]
    _import(client, job["safety_backup"], project)
    assert _node(client, agent)["name"] == "renamed"
    assert _node(client, later)["name"] == "later"
    assert (workspace / "new.txt").read_text() == "new"
    _start(client, agent)
    assert agent_text(run_turn(client, agent, "still working?"))


def test_restore_an_empty_project_preset_list(client):
    project = _project(client)
    path = _export(client, project, graph=True)
    presets = f"/api/presets?project={project}"
    assert client.post(presets, json={"name": "Later"}).status_code == 201
    _import(client, path, project, graph=True)
    assert client.get(presets).json() == []


def test_restore_a_deleted_project(app, client):
    project = client.post("/api/projects", json={"name": "gone"}).json()["id"]
    presets = f"/api/presets?project={project}"
    saved = client.post(presets, json={"name": "Local"}).json()
    agent = create_agent(client, "a", project=project)["id"]
    _start(client, agent)
    run_turn(client, agent, "remember this")
    (_workspace(app, agent) / "notes.txt").write_text("notes")
    path = _export(client, project, **ALL)
    assert client.delete(f"/api/projects/{project}").status_code == 200
    assert not (app.state.services.config.project_dir(project) / "presets").exists()
    other = create_agent(client, "other")["id"]
    _start(client, other)
    run_turn(client, other, "elsewhere")  # takes numbers the restored rows had

    _import(client, path)
    assert [p["name"] for p in client.get("/api/projects").json()][-1] == "gone"
    assert client.get(presets).json() == [saved]
    assert _node(client, agent)["runtime_ref"] is None  # its container is gone
    transcript = client.get(f"/api/agents/{agent}/transcript").json()
    assert "remember this" in [r["data"].get("text") for r in transcript]
    rows = client.get(f"/api/agents/{other}/transcript").json()
    assert "elsewhere" in [r["data"].get("text") for r in rows]
    _start(client, agent)  # a new container gets the files
    assert (_workspace(app, agent) / "notes.txt").read_text() == "notes"


def test_the_default_holds_sessions_but_no_history_or_files(app, client):
    project = _project(client)
    agent = create_agent(client, "a")["id"]
    _start(client, agent)
    run_turn(client, agent, "a private sentence")
    path = _export(client, project)
    with zipfile.ZipFile(path) as archive:
        content = b"".join(archive.read(name) for name in archive.namelist())
        assert not any("transcript" in n or "workspaces" in n for n in archive.namelist())
    assert b"a private sentence" not in content
    session = _node(client, agent)["session_id"]
    assert session.encode() in content

    app.state.services.graph.update_agent(agent, session_id="another")
    _import(client, path, project)
    assert _node(client, agent)["session_id"] == session
    # The history that is here stays.
    rows = client.get(f"/api/agents/{agent}/transcript").json()
    assert "a private sentence" in [r["data"].get("text") for r in rows]


def test_without_chats_the_current_session_stays(app, client):
    project = _project(client)
    agent = create_agent(client, "a")["id"]
    app.state.services.graph.update_agent(agent, session_id="old-session")
    path = _export(client, project, graph=True, chats=False)
    with zipfile.ZipFile(path) as archive:
        assert b"old-session" not in b"".join(archive.read(n) for n in archive.namelist())
    app.state.services.graph.update_agent(agent, session_id="current")
    _import(client, path, project)
    assert _node(client, agent)["session_id"] == "current"


def test_dashboard_backup_holds_every_project_and_the_settings(app, client):
    second = client.post("/api/projects", json={"name": "second"}).json()["id"]
    agents = [create_agent(client, "a")["id"], create_agent(client, "b", project=second)["id"]]
    settings = client.get("/api/settings").json()
    client.put("/api/settings", json={**settings, "autocompact_tokens": 77_000})
    path = _export(client)
    listed = client.get("/api/backups").json()["backups"]
    assert [(b["path"], b["kind"], len(b["projects"])) for b in listed] == [(path, "all", 2)]

    client.put("/api/settings", json=settings)
    for agent in agents:
        client.patch(f"/api/nodes/{agent}", json={"name": "changed"})
    # From a project's settings only that project is taken out of it.
    _import(client, path, second)
    assert [_node(client, a)["name"] for a in agents] == ["changed", "b"]
    assert client.get("/api/settings").json() == settings
    _import(client, path)
    assert [_node(client, a)["name"] for a in agents] == ["a", "b"]
    assert client.get("/api/settings").json()["autocompact_tokens"] == 77_000


def test_requests_that_make_no_sense_are_refused(client, tmp_path):
    project = _project(client)
    nothing = {"graph": False, "chats": False, "messages": False, "workspaces": False}
    body = {"project": project, "sections": nothing}
    assert client.post("/api/backups/export", json=body).status_code == 400
    body = {"folder": "/etc"}
    assert client.post("/api/backups/export", json=body).status_code == 403
    assert client.post("/api/backups/import", json={"path": "/etc/passwd"}).status_code == 403
    other = client.post("/api/projects", json={}).json()["id"]
    path = _export(client, project)
    response = client.post("/api/backups/import", json={"path": path, "project": other})
    assert response.status_code == 400
    name = os.path.basename(path)
    assert client.delete(f"/api/backups/{name}").status_code == 204
    assert client.get("/api/backups").json()["backups"] == []


def test_a_damaged_backup_changes_nothing(app, client):
    project = _project(client)
    agent = create_agent(client, "a")["id"]
    path = _export(client, project)
    client.patch(f"/api/nodes/{agent}", json={"name": "current"})
    damaged = path.replace(".zip", "-damaged.zip")
    with zipfile.ZipFile(path) as old, zipfile.ZipFile(damaged, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            new.writestr(name, b"{broken" if name.endswith("channels.jsonl") else data)
            if name.endswith("channels.jsonl"):
                assert data == b""
    body = {"path": damaged, "project": project}
    assert client.post("/api/backups/import", json=body).status_code == 202
    assert _job(client)["state"] == "failed"
    assert _node(client, agent)["name"] == "current"
    _start(client, agent)  # the project is not held back any more


# ---------------------------------------------------------------------- trees


def _tar(*entries):
    out = BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, kind, value in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE:
                info.size = len(value)
                tar.addfile(info, BytesIO(value))
            else:
                info.linkname = value
                tar.addfile(info)
    out.seek(0)
    return out


@pytest.mark.parametrize(
    "entries",
    [
        [("../out.txt", tarfile.REGTYPE, b"x")],
        [("/out.txt", tarfile.REGTYPE, b"x")],
        [("link", tarfile.SYMTYPE, "OUT"), ("link/out.txt", tarfile.REGTYPE, b"x")],
        [("link", tarfile.SYMTYPE, "OUT/out.txt"), ("link", tarfile.REGTYPE, b"x")],
        [("hard", tarfile.LNKTYPE, "OUT/out.txt")],
        [("device", tarfile.CHRTYPE, "")],
    ],
)
def test_an_archive_cannot_write_outside_its_folder(tmp_path, entries):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "kept.txt").write_text("kept")
    entries = [
        (n, k, v.replace("OUT", str(outside)) if isinstance(v, str) else v) for n, k, v in entries
    ]
    with pytest.raises(BadArchive):
        trees.unpack(_tar(*entries), tmp_path, "target", lambda _n: None)
    assert list(outside.iterdir()) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["outside", "target"]
    assert [p.name for p in (tmp_path / "target").iterdir()] == ["kept.txt"]


def test_unpack_replaces_read_only_folders(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    for root, text in ((source, "new"), (target, "old")):
        (root / "cache").mkdir(parents=True)
        (root / "cache" / "file").write_text(text)
        (root / "cache").chmod(0o555)
    out = BytesIO()
    assert trees.pack(tmp_path, "source", out, lambda _n: None) == []
    out.seek(0)
    trees.unpack(out, tmp_path, "target", lambda _n: None)
    assert (target / "cache" / "file").read_text() == "new"
    assert [p.name for p in target.iterdir()] == ["cache"]
    (source / "cache").chmod(0o755)
