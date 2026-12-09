"""Sharing by level through the API on the fake runtime (PLAN.md 11.7)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from agent_dashboard.shared.feature import ANET_SOURCE
from agent_dashboard.testing import create_agent, shared_root, wait_until

from .conftest import link_counts, snapshot


def project_id(client) -> str:
    return client.get("/api/projects").json()[0]["id"]


def share(client, level, target, source, **kw):
    body = {"level": level, "target": target, "source": str(source), **kw}
    response = client.post("/api/shares", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def folder(client, project=None):
    return shared_root(client.app.state.services, project)


def test_project_share_is_a_hardlinked_mirror_seen_by_every_agent(client, sources):
    src, _ = sources
    pid = project_id(client)
    a = create_agent(client, "a")
    s = share(client, "project", pid, src)
    assert s["status"] == "ready" and s["method"] == "hardlink"
    assert s["path"] == "links/project/project-data"
    mirrored = folder(client) / "links" / "project" / "project-data"
    assert os.stat(mirrored / "a.txt").st_ino == os.stat(src / "a.txt").st_ino
    eff = client.get(f"/api/shares/effective/{a['id']}").json()
    assert [(e["name"], e["level"], e["target_name"]) for e in eff] == [
        ("project-data", "project", "empty_project")
    ]
    assert eff[0]["agent_path"] == str(mirrored)
    files = json.loads((folder(client) / "agents" / a["id"] / "files.json").read_text())
    assert files["files"][0]["path"] == str(mirrored)
    # Same name twice at one level is refused.
    response = client.post(
        "/api/shares", json={"level": "project", "target": pid, "source": str(src)}
    )
    assert response.status_code == 400


def test_levels_apply_by_hierarchy(client, sources):
    src, _ = sources
    pid = project_id(client)
    group = client.post("/api/nodes", json={"kind": "group", "name": "G"}).json()
    inner = client.post(
        "/api/nodes", json={"kind": "group", "name": "Inner", "parent": group["id"]}
    ).json()
    member = create_agent(client, "member", parent=inner["id"])
    outsider = create_agent(client, "outsider")
    share(client, "group", group["id"], src / "docs")
    share(client, "task", outsider["id"], src / "a.txt")
    share(client, "shared", "", src / "run.sh")
    second = client.post("/api/projects", json={"name": "second"}).json()

    def names(agent):
        return {
            (e["name"], e["level"]) for e in client.get(f"/api/shares/effective/{agent}").json()
        }

    assert names(member["id"]) == {("docs", "group"), ("run.sh", "shared")}
    assert names(outsider["id"]) == {("a.txt", "task"), ("run.sh", "shared")}
    assert (folder(client) / "links" / "group" / group["id"] / "docs" / "b.md").exists()
    assert (folder(client) / "links" / "task" / outsider["id"] / "a.txt").exists()
    # The shared level reaches projects created later.
    wait_until(lambda: (folder(client, second["id"]) / "links" / "shared" / "run.sh").exists())
    listed = {s["name"] for s in client.get("/api/shares", params={"project": pid}).json()}
    assert listed == {"docs", "a.txt", "run.sh"}
    # A member that leaves the group loses the group's share.
    client.post(f"/api/nodes/{member['id']}/move", json={"parent": None})
    assert names(member["id"]) == {("run.sh", "shared")}


def test_deleting_agent_group_and_project_never_touches_sources(client, sources, guarded):
    src, outside = sources
    before = snapshot(src, outside)
    counts = link_counts(src)
    with guarded(src, outside):
        second = client.post("/api/projects", json={"name": "second"}).json()
        group = client.post(
            "/api/nodes", json={"kind": "group", "name": "G", "project": second["id"]}
        ).json()
        agent = create_agent(client, "x", project=second["id"])
        share(client, "task", agent["id"], src)
        share(client, "group", group["id"], src / "docs")
        share(client, "project", second["id"], src, name="again")
        share(client, "shared", "", src, name="everyone")
        s = share(client, "project", project_id(client), src, name="refreshed")
        assert client.post(f"/api/shares/{s['id']}/refresh").status_code == 200
        second_folder = folder(client, second["id"])
        assert (second_folder / "links" / "task" / agent["id"] / "project-data").exists()
        assert client.delete(f"/api/nodes/{agent['id']}").status_code in (200, 204)
        assert client.delete(f"/api/nodes/{group['id']}").status_code in (200, 204)
        assert not (second_folder / "links" / "task" / agent["id"]).exists()
        assert not (second_folder / "links" / "group" / group["id"]).exists()
        response = client.delete(f"/api/projects/{second['id']}", params={"confirm": True})
        assert response.status_code in (200, 204), response.text
        services = client.app.state.services
        assert not (services.config.project_dir(second["id"]) / "shared").exists()
        for s in client.get("/api/shares").json():
            assert client.delete(f"/api/shares/{s['id']}").status_code == 204
    assert snapshot(src, outside) == before
    assert link_counts(src) == counts
    assert client.get("/api/shares").json() == []


def test_path_policy_applies(client, sources, tmp_path, monkeypatch):
    src, _ = sources
    pid = project_id(client)
    elsewhere = tmp_path / "not-allowed"
    elsewhere.mkdir()
    body = {"level": "project", "target": pid, "source": str(elsewhere)}
    assert client.post("/api/shares", json=body).status_code == 403
    # The app's own state is always refused, even inside an allowed root.
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(tmp_path))
    state = client.app.state.services.config.state_dir
    body["source"] = str(state)
    assert client.post("/api/shares", json=body).status_code == 403
    # A symlink in an allowed place that points to a refused place is refused.
    (tmp_path / "allowed" / "sneaky").symlink_to(state)
    body["source"] = str(tmp_path / "allowed" / "sneaky")
    assert client.post("/api/shares", json=body).status_code == 403
    # The policy is checked again at every refresh: a share whose path is no longer
    # allowed is taken down.
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(tmp_path / "allowed"))
    s = share(client, "project", pid, src)
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(elsewhere))
    after = client.post(f"/api/shares/{s['id']}/refresh").json()
    assert after["status"] == "failed" and "outside the allowed roots" in after["detail"]
    assert not (folder(client) / "links" / "project" / "project-data").exists()


def test_watcher_refreshes_after_changes(client, sources):
    src, _ = sources
    s = share(client, "project", project_id(client), src)
    mirrored = folder(client) / "links" / "project" / "project-data"
    (src / "added.txt").write_text("new file\n")
    (src / "a.txt").rename(src / "renamed.txt")
    wait_until(lambda: (mirrored / "added.txt").exists(), timeout=15)
    wait_until(lambda: (mirrored / "renamed.txt").exists() and not (mirrored / "a.txt").exists())
    assert client.get(f"/api/shares/{s['id']}").json()["status"] == "ready"


def test_copy_is_frozen_and_upload_is_a_copy(client, sources):
    src, _ = sources
    pid = project_id(client)
    s = share(client, "project", pid, src / "docs", mode="copy", name="frozen")
    assert s["method"] == "copy" and s["files"] == 3
    frozen = folder(client) / "links" / "project" / "frozen"
    assert os.stat(frozen / "b.md").st_ino != os.stat(src / "docs" / "b.md").st_ino
    (src / "docs" / "b.md").write_text("changed\n")
    assert (frozen / "b.md").read_text() == "# beta\n"
    assert client.post(f"/api/shares/{s['id']}/refresh").status_code == 400
    up = client.post(
        "/api/uploads", files=[("files", ("notes.txt", b"dropped\n"))], data={"paths": "notes.txt"}
    ).json()[0]
    body = {"level": "project", "target": pid, "source_kind": "upload", "source": up["id"]}
    assert client.post("/api/shares", json=body | {"mode": "mirror"}).status_code == 400
    u = client.post("/api/shares", json=body | {"mode": "copy"}).json()
    assert (folder(client) / "links" / "project" / "notes.txt").read_text() == "dropped\n"
    client.delete(f"/api/shares/{u['id']}")
    assert not (folder(client) / "links" / "project" / "notes.txt").exists()


def test_mount_mode_on_the_fake_runtime(client, sources):
    """The mount alternative: on a runtime without containers the link embed is a symlink,
    placed when the agent starts."""
    src, _ = sources
    a = create_agent(client, "a")
    s = share(client, "task", a["id"], src, mode="mount")
    assert s["status"] == "pending"
    client.post(f"/api/agents/{a['id']}/start")
    wait_until(lambda: client.get(f"/api/shares/{s['id']}").json()["status"] == "ready")
    eff = client.get(f"/api/shares/effective/{a['id']}").json()[0]
    assert os.readlink(eff["agent_path"]) == str(src)
    back = client.patch(f"/api/shares/{s['id']}", json={"mode": "mirror"}).json()
    assert back["method"] == "hardlink"
    assert not os.path.lexists(eff["agent_path"])


def test_preview_estimates_copies(client, sources, monkeypatch):
    src, _ = sources
    body = {"level": "project", "target": project_id(client), "source": str(src)}
    preview = client.post("/api/shares/preview", json=body).json()
    assert preview["estimate"]["copy_files"] == 0 and preview["estimate"]["files"] == 7
    assert preview["agent_path"] == "/agentdash/links/project/project-data"
    uid = os.geteuid()
    monkeypatch.setattr("agent_dashboard.sharing.service.os.geteuid", lambda: uid + 1)
    preview = client.post("/api/shares/preview", json=body).json()
    assert preview["estimate"]["copy_files"] == 7
    assert "files you do not own" in preview["summary"]


def test_bundles_are_files_and_apply_at_a_level(client, sources):
    src, _ = sources
    body = {
        "name": "Paper sources",
        "description": "first words",
        "entries": [
            {"path": str(src / "docs"), "mode": "link", "via": "mirror", "name": "docs"},
            {"path": str(src / "a.txt"), "mode": "copy", "via": "mirror", "name": None},
            {"path": "/etc", "mode": "link", "via": "mirror", "name": None},
        ],
    }
    bundle = client.post("/api/bundles", json=body).json()
    assert bundle["id"] == "paper-sources"
    path = client.app.state.services.config.config_dir / "bundles" / "paper-sources.yml"
    assert "Paper sources" in path.read_text()
    # Edited by hand: still loads.
    path.write_text(path.read_text().replace("first words", "hand-edited"))
    assert client.get("/api/bundles/paper-sources").json()["description"] == "hand-edited"
    a = create_agent(client, "a")
    result = client.post(
        "/api/bundles/paper-sources/apply", json={"level": "task", "target": a["id"]}
    ).json()
    assert sorted(s["name"] for s in result["shares"]) == ["a.txt", "docs"], result
    assert len(result["errors"]) == 1 and "/etc" in result["errors"][0]
    assert {s["bundle"] for s in result["shares"]} == {"paper-sources"}
    # Applying again keeps what is there.
    again = client.post(
        "/api/bundles/paper-sources/apply", json={"level": "task", "target": a["id"]}
    ).json()
    assert sorted(s["id"] for s in again["shares"]) == sorted(s["id"] for s in result["shares"])
    # Broken files are listed with the error, not dropped.
    (path.parent / "broken.yml").write_text("entries: 5\n")
    broken = [b for b in client.get("/api/bundles").json() if b["id"] == "broken"][0]
    assert broken["errors"]
    assert client.delete("/api/bundles/broken").status_code == 204


def test_bundles_in_create_dialog_and_preset(client, sources, dashboard_home):
    src, _ = sources
    client.put(
        "/api/bundles/data",
        json={"name": "Data", "entries": [{"path": str(src / "docs"), "name": "d"}]},
    )
    # Ticked in the create dialog.
    a = create_agent(client, "a", bundles=["data"])
    assert [e["name"] for e in client.get(f"/api/shares/effective/{a['id']}").json()] == ["d"]
    # Named in a user preset.
    preset = dashboard_home / "config" / "presets" / "with-data"
    preset.mkdir(parents=True)
    (preset / "preset.yml").write_text("name: With data\nbundles: [data]\n")
    (preset / "instructions.md").write_text("hi\n")
    node = client.post("/api/presets/with-data/instantiate", json={"name": "p"}).json()
    agent_id = node.get("id") or node["node"]["id"]
    wait_until(lambda: client.get(f"/api/shares/effective/{agent_id}").json())
    assert client.get("/api/presets/with-data").json()["bundles"] == ["data"]


# ---------------------------------------------------------------------- anet files


@pytest.mark.parametrize("as_json", [False, True])
def test_anet_files_lists_what_is_shared(client, sources, as_json):
    """The real ``anet`` (installed in the shared folder) reads the agent's files.json."""
    src, _ = sources
    a = create_agent(client, "a")
    client.post(f"/api/agents/{a['id']}/start")
    share(client, "project", project_id(client), src)
    share(client, "task", a["id"], src / "a.txt", mode="copy")
    services = client.app.state.services
    agent = services.graph.get_agent(a["id"])
    box = services.runtimes.get("fake").mailbox_dir(agent)
    anet = folder(client) / "bin" / "anet"
    assert anet.read_bytes() == ANET_SOURCE.read_bytes()
    args = [sys.executable, str(anet), "files"] + (["--json"] if as_json else [])
    out = subprocess.run(
        args,
        env={"AGENT_NET_DIR": str(box), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    if as_json:
        names = {f["name"] for f in json.loads(out.stdout)["files"]}
        assert names == {"project-data", "a.txt"}
    else:
        assert "project-data" in out.stdout and "project level" in out.stdout
        assert str(folder(client) / "links" / "project" / "project-data") in out.stdout
        assert "a.txt" in out.stdout and "copy" in out.stdout
