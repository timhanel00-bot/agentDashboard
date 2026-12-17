"""User presets saved from the dashboard: create, change, delete, and their logos."""

from __future__ import annotations

import base64
import struct
import zlib

import pytest
import yaml

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.presets import writer
from agent_dashboard.presets.logo import MAX_LOGO_BYTES, BadLogo, logo_kind
from agent_dashboard.presets.writer import PresetWrite
from agent_dashboard.testing import add_agent

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><circle r="4"/></svg>'


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width: int = 1, height: int = 1) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\0" + b"\xff" * 4))
        + chunk(b"IEND", b"")
    )


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture
def user_dir(app):
    return app.state.services.config.presets_dir


def save(client, **fields) -> dict:
    response = client.post("/api/presets", json={"name": "Linter", **fields})
    assert response.status_code == 201, response.text
    return response.json()


def test_a_saved_preset_is_listed_and_starts_agents(client, user_dir):
    made = save(
        client,
        name="  Größe &  Lint ",
        description="Checks style",
        instructions="Check the style.\n",
        capabilities=["repos.pr", "repos.manage"],
        skills=["repo-workflow"],
        rank="mid",
        runtime="fake",
    )
    assert (made["id"], made["name"], made["source"]) == ("groe-lint", "Größe & Lint", "user")
    assert made["default_cli"] and made["logo"] is None and not made["overrides_builtin"]
    assert made in client.get("/api/presets").json()
    assert sorted(p.name for p in user_dir.iterdir()) == ["groe-lint"]
    on_disk = yaml.safe_load((user_dir / "groe-lint" / "preset.yml").read_text())
    assert "agent_cli" not in on_disk and on_disk["capabilities"] == ["repos.manage", "repos.pr"]

    agent = client.post("/api/presets/groe-lint/instantiate", json={}).json()
    assert agent["role_instructions"] == "Check the style."
    assert agent["capabilities"] == ["repos.manage", "repos.pr"]
    assert agent["skills"] == ["repo-workflow"] and agent["options"]["rank"] == "mid"


def test_ids_never_collide(client):
    assert save(client, name="Worker")["id"] == "worker-2"  # never an override of a built-in
    assert save(client)["id"] == "linter" and save(client)["id"] == "linter-2"
    assert save(client, name="日本")["id"] == "preset"
    assert save(client, name="../../etc/x")["id"] == "etc-x"


def test_changes_keep_the_id_and_what_was_not_sent(client, user_dir):
    made = save(client, logo=b64(SVG))
    (user_dir / "linter" / "notes.txt").write_text("mine")
    body = {"name": "Style", "agent_cli": "claude", "model": None, "effort": None}
    changed = client.put("/api/presets/linter", json=body).json()
    assert (changed["id"], changed["name"], changed["logo"]) == ("linter", "Style", made["logo"])
    assert not changed["default_cli"]  # named, though it is the default CLI
    assert (user_dir / "linter" / "notes.txt").read_text() == "mine"

    swapped = client.put("/api/presets/linter", json={**body, "logo": b64(png())}).json()
    assert swapped["logo"] not in (None, made["logo"])
    assert client.get(swapped["logo"]).headers["content-type"] == "image/png"
    assert not (user_dir / "linter" / "logo.svg").exists()
    assert client.put("/api/presets/linter", json={**body, "logo": None}).json()["logo"] is None
    assert client.get("/api/presets/linter/logo").status_code == 404


def test_deleting_leaves_its_agents_and_its_id_alone(client, user_dir):
    save(client, instructions="Lint.", capabilities=["network.read"], runtime="fake")
    agent = client.post("/api/presets/linter/instantiate", json={}).json()
    assert client.delete("/api/presets/linter").status_code == 204
    assert list(user_dir.iterdir()) == []
    assert client.get("/api/presets/linter").status_code == 404
    assert client.get("/api/network").json()["nodes"] == [agent]
    # The agent still names it, so another preset must not give the agent its look.
    assert save(client)["id"] == "linter-2"


async def test_agents_cannot_spawn_options_the_user_put_into_a_preset(services):
    presets = services.get("presets")
    presets.create(PresetWrite(name="Opener", capabilities=["repos.manage", "repos.pr"]))
    boss = add_agent(services, "boss", capabilities=["repos.manage"], options={"manager": True})
    with pytest.raises(ControlDenied, match="repos.pr"):
        await services.get("control").handle(
            boss.id, "tasks.spawn", {"preset": "opener", "start": False}
        )


def test_a_changed_built_in_preset_is_an_own_version_until_it_is_reset(client, user_dir):
    before = client.get("/api/presets/worker").json()
    mine = client.put("/api/presets/worker", json={"name": "Mine", "wake_interval_s": 60}).json()
    assert (mine["id"], mine["source"], mine["overrides_builtin"]) == ("worker", "user", True)
    assert client.post("/api/presets/worker/instantiate", json={}).json()["name"] == "Mine"
    assert client.put("/api/presets/worker", json={"name": "Again"}).json()["name"] == "Again"
    assert client.delete("/api/presets/worker").status_code == 204
    assert client.get("/api/presets/worker").json() == before
    refused = client.delete("/api/presets/worker")
    assert refused.status_code == 400 and "built-in" in refused.json()["detail"]


def test_the_palette_keeps_the_users_order(client, user_dir):
    def order():
        return client.get("/api/preset-order").json()["order"]

    start = order()
    assert start[:2] == ["worker", ":blank"]
    wanted = ["reviewer", ":blank", *[i for i in start if i not in ("reviewer", ":blank")]]
    saved = client.put("/api/preset-order", json={"order": [*wanted, "gone"]})
    assert saved.json()["order"] == order() == wanted
    assert [p["id"] for p in client.get("/api/presets").json()] == [
        i for i in wanted if i != ":blank"
    ]
    save(client)  # new ones come last, and a changed built-in one keeps its place
    client.put("/api/presets/reviewer", json={"name": "Mine", "order": 500})
    assert order() == [*wanted, "linter"]
    assert client.put("/api/preset-order", json={"order": ["a", "a"]}).status_code == 400
    (user_dir / "order.yml").write_text("{broken")
    assert order()[:2] == ["worker", ":blank"]


def test_unknown_presets_are_not_found(client):
    assert client.put("/api/presets/nope", json={"name": "Mine"}).status_code == 404
    assert client.delete("/api/presets/nope").status_code == 404


@pytest.mark.parametrize(
    ("fields", "status", "problem"),
    [
        ({"name": "  "}, 422, "name"),
        ({"capabilities": ["root.everything"]}, 422, "root.everything"),
        ({"skills": ["no-such-skill", "../x"]}, 400, "no-such-skill"),
        ({"runtime": "nope"}, 400, "nope"),
        ({"surprise": 1}, 422, "surprise"),
        ({"logo": "not base64!"}, 400, "base64"),
        ({"logo": b64(b"<html><script>1</script></html>")}, 400, "neither a PNG nor an SVG"),
        ({"logo": b64(b"x" * (MAX_LOGO_BYTES + 1))}, 400, "larger than 512 KiB"),
    ],
)
def test_bad_presets_are_refused_and_leave_nothing(client, user_dir, fields, status, problem):
    response = client.post("/api/presets", json={"name": "Linter", **fields})
    assert response.status_code == status and problem in response.text
    assert not user_dir.exists() or list(user_dir.iterdir()) == []


def test_a_failed_write_leaves_the_old_preset(client, user_dir, monkeypatch):
    save(client, description="old")
    monkeypatch.setattr(writer, "preset_yml", lambda _: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        writer.update(user_dir / "linter", PresetWrite(name="New"), None)
    with pytest.raises(ZeroDivisionError):
        writer.create(user_dir, "other", PresetWrite(name="New"), None)
    assert [p.name for p in user_dir.iterdir()] == ["linter"]
    assert client.get("/api/presets/linter").json()["description"] == "old"


def test_logos_are_served_so_that_no_script_runs(client, user_dir):
    script = SVG.replace(b"<circle", b"<script>alert(1)</script><circle")
    made = save(client, logo=b64(script))
    response = client.get(made["logo"])
    assert response.content == script
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.headers["x-content-type-options"] == "nosniff"
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "sandbox" in policy and "allow" not in policy
    # A file put there by hand is checked as well, and its content decides the type.
    (user_dir / "linter" / "logo.svg").write_bytes(png())
    assert client.get("/api/presets/linter/logo").headers["content-type"] == "image/png"
    (user_dir / "linter" / "logo.svg").write_bytes(b"<html/>")
    assert client.get("/api/presets/linter/logo").status_code == 404


def test_logo_kind_goes_by_content():
    assert logo_kind(SVG) == "svg" and logo_kind(png()) == "png"
    assert logo_kind(b'<?xml version="1.0"?><!DOCTYPE svg>' + SVG) == "svg"
    bad = {
        "not an SVG without namespace": b"<svg/>",
        "entities": b'<!DOCTYPE svg [<!ENTITY a "b">]>' + SVG,
        "cut SVG": SVG[:-3],
        "empty": b"",
        "JPEG": b"\xff\xd8\xff\xe0",
        "only the signature": png()[:8],
        "cut PNG": png()[:-4],
        "something after the PNG": png() + SVG,
        "wrong checksum": png()[:-1] + b"\0",
        "huge picture": png(100_000, 100_000),
    }
    for what, data in bad.items():
        with pytest.raises(BadLogo):
            logo_kind(data)
            pytest.fail(what)


def test_project_presets_are_separate_from_general_and_other_projects(client):
    first = client.get("/api/projects").json()[0]["id"]
    second = client.post("/api/projects", json={"name": "second"}).json()["id"]
    here, there = {"project": first}, {"project": second}
    general = client.get("/api/presets").json()
    assert any(p["id"] == "worker" for p in general)
    assert client.get("/api/presets", params=here).json() == []
    assert client.get("/api/preset-order", params=here).json() == {"order": []}
    assert client.get("/api/presets?project=unknown").status_code == 404

    body = {"name": "Worker", "instructions": "Project work", "logo": b64(SVG)}
    own = client.post("/api/presets", params=here, json=body).json()
    assert own["id"] != "worker" and not own["overrides_builtin"]
    assert client.get(own["logo"]).content == SVG
    assert client.get("/api/presets", params=here).json() == [own]
    assert client.get("/api/presets", params=there).json() == []
    other = client.post("/api/presets", params=there, json=body).json()
    assert other["id"] != own["id"]
    path = f"/api/presets/{own['id']}"
    assert client.get(path).status_code == 404
    assert client.delete(path, params=there).status_code == 404
    assert client.put("/api/presets/worker", params=here, json=body).status_code == 404
    assert client.post(f"{path}/instantiate", json=there).status_code == 404
    node = client.post(f"{path}/instantiate", json=here).json()
    assert node["project"] == first and node["role_instructions"] == "Project work"
    assert client.put(path, params=here, json={"name": "Edited"}).json()["id"] == own["id"]
    assert client.delete(path, params=here).status_code == 204
    assert client.get("/api/presets", params=here).json() == []
    assert client.get("/api/presets", params=there).json() == [other]
    assert client.get("/api/presets").json() == general


def test_project_order_does_not_change_general(client):
    project = {"project": client.get("/api/projects").json()[0]["id"]}
    general = client.get("/api/preset-order").json()
    ids = [
        client.post("/api/presets", params=project, json={"name": name}).json()["id"]
        for name in ("Zulu", "Alpha")
    ]
    order = {"order": ids}
    assert client.put("/api/preset-order", params=project, json=order).json() == order
    assert client.get("/api/preset-order", params=project).json() == order
    assert [p["id"] for p in client.get("/api/presets", params=project).json()] == ids
    assert client.get("/api/preset-order").json() == general


async def test_spawn_uses_only_the_callers_project_presets(services):
    first = services.projects.default_id()
    second = services.projects.create("second").id
    own = services.get("presets").for_project(first).create(PresetWrite(name="Analyst"))
    boss = add_agent(services, "Boss", project=first, options={"manager": True})
    other = add_agent(services, "Other", project=second, options={"manager": True})
    control = services.get("control")
    args = {"preset": own.id, "start": False}
    made = await control.handle(boss.id, "tasks.spawn", args)
    assert services.graph.get_agent(made["agent"]).preset == own.id
    with pytest.raises(ControlError, match="unknown preset"):
        await control.handle(other.id, "tasks.spawn", args)
