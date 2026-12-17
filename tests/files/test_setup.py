"""A node's setup (PLAN.md 11.19): files placed where the agent needs them, read anew per
agent, carried by copies and presets."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_dashboard.files import destination as dest
from agent_dashboard.testing import create_agent, wait_until


@pytest.fixture
def host(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "hostroot"
    (root / "env" / "bin").mkdir(parents=True)
    (root / "env" / "bin" / "tool").write_text("v1")
    (root / "gitconfig").write_text("[user]\n  name = me\n")
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(root))
    return root


def fake(client):
    return client.app.state.services.runtimes.get("fake")


def home(client, agent_id: str) -> Path:
    node = client.app.state.services.graph.get_agent(agent_id)
    return fake(client)._dir(node) / "home"


def start(client, agent_id: str) -> None:
    assert client.post(f"/api/agents/{agent_id}/start").status_code == 200


def embeds(client, agent_id: str) -> list[dict]:
    return client.get(f"/api/agents/{agent_id}/embeds").json()


def paste(client, node_id: str) -> str:
    answer = client.post("/api/nodes/paste", json={"nodes": [node_id], "mode": "copy"})
    assert answer.status_code == 200, answer.text
    return answer.json()["nodes"][0]["id"]


def test_destinations_are_normalised_and_the_dashboard_folders_refused():
    assert dest.normalise("/home/dev/.config/x/") == "~/.config/x"
    assert dest.normalise("~") == "~" and dest.normalise("/workspace") == "/workspace"
    for bad in ("/etc/passwd", "~/../x", "~/.terok/network", "relative", ""):
        with pytest.raises(dest.DestinationRefused):
            dest.normalise(bad)
    shared = ["~/.claude", "~/.config/gh"]
    with pytest.raises(dest.DestinationRefused, match="shared by every agent"):
        dest.refuse_shared("~/.claude/skills", shared)
    # A folder merged into the home reaches a shared folder only when it has one.
    dest.refuse_shared("~", shared, ["bin", "bin/tool", ".config"])
    with pytest.raises(dest.DestinationRefused, match="every agent shares"):
        dest.refuse_shared("~", shared, ["bin", ".config/gh/hosts.yml"])
    assert dest.container_path("~/.gitconfig") == "/home/dev/.gitconfig"


def test_a_setup_file_lands_where_asked_runs_its_command_and_is_read_anew_for_a_copy(client, host):
    agent = create_agent(client, "dev")
    made = client.post(
        f"/api/agents/{agent['id']}/embeds",
        json={
            "source_kind": "path", "source": str(host / "env"), "destination": "~/.local",
            "fresh": True, "run": "./bin/tool --install",
        },
    )  # fmt: skip
    assert made.status_code == 201, made.text
    assert made.json()["destination"] == "~/.local" and made.json()["setup"] is True
    start(client, agent["id"])
    assert (home(client, agent["id"]) / ".local" / "bin" / "tool").read_text() == "v1"
    assert any(run[2] == "./bin/tool --install" for run in fake(client).runs)
    # The user updates the folder (git pull): a copy made afterwards gets the new content,
    # the original keeps what it got.
    (host / "env" / "bin" / "tool").write_text("v2")
    copy = paste(client, agent["id"])
    start(client, copy)
    wait_until(lambda: (home(client, copy) / ".local/bin/tool").is_file())
    assert (home(client, copy) / ".local" / "bin" / "tool").read_text() == "v2"
    assert (home(client, agent["id"]) / ".local" / "bin" / "tool").read_text() == "v1"
    # Removing it never deletes the folder it was merged into.
    (home(client, agent["id"]) / ".local" / "mine").write_text("keep")
    embed_id = embeds(client, agent["id"])[0]["id"]
    assert client.delete(f"/api/agents/{agent['id']}/embeds/{embed_id}").status_code == 204
    assert (home(client, agent["id"]) / ".local" / "mine").read_text() == "keep"


def test_bad_destinations_are_refused(client, host):
    agent = create_agent(client, "dev")
    for bad in ("/etc/x", "~/.terok/instructions.md", "~/../../x"):
        answer = client.post(
            f"/api/agents/{agent['id']}/embeds",
            json={"source_kind": "path", "source": str(host / "gitconfig"), "destination": bad},
        )
        assert answer.status_code == 400, (bad, answer.text)


def test_a_copy_takes_the_setup_only(client, host):
    project = client.get("/api/projects").json()[0]["id"]
    group = client.post(
        "/api/nodes",
        json={"kind": "group", "name": "Team", "project": project, "agent_cli": "codex",
              "model": "gpt-x", "thinking": "xhigh"},
    ).json()  # fmt: skip
    agent = create_agent(client, "dev", parent=group["id"])
    base = f"/api/agents/{agent['id']}/embeds"
    for body in (
        {"source": str(host / "gitconfig"), "destination": "~/.gitconfig"},
        {"source": str(host / "env"), "setup": False},
    ):
        assert client.post(base, json={"source_kind": "path", **body}).status_code == 201
    share = client.post(
        "/api/shares", json={"level": "task", "target": agent["id"], "source": str(host / "env")}
    )
    assert share.status_code == 201, share.text

    copy = paste(client, group["id"])
    state = client.app.state.services.graph.load()
    new_group = state.nodes[copy]
    assert (new_group.agent_cli, new_group.model, new_group.thinking) == ("codex", "gpt-x", "xhigh")
    (new_agent,) = [n for n in state.descendants(copy)]
    copied = embeds(client, new_agent)
    assert [(e["name"], e["destination"]) for e in copied] == [("gitconfig", "~/.gitconfig")]
    shares = [s for s in client.get("/api/shares").json() if s["target"] == new_agent]
    assert [s["name"] for s in shares] == ["env"]
    start(client, new_agent)
    assert (home(client, new_agent) / ".gitconfig").read_text().startswith("[user]")


def test_a_preset_gives_its_files_to_each_new_agent_once(client, host):
    made = client.post(
        "/api/presets",
        json={
            "name": "Personal",
            "files": [
                {"path": str(host / "gitconfig"), "destination": "/home/dev/.gitconfig"},
                {"path": str(host / "env"), "destination": "~/.local", "run": "true"},
            ],
        },
    )
    assert made.status_code == 201, made.text
    preset = made.json()
    assert [f["destination"] for f in preset["files"]] == ["~/.gitconfig", "~/.local"]
    assert preset["files"][0]["fresh"] is True
    yml = (client.app.state.services.config.presets_dir / preset["id"] / "preset.yml").read_text()
    assert "~/.gitconfig" in yml

    agent = create_agent(client, "dev", preset=preset["id"])
    wait_until(lambda: len(embeds(client, agent["id"])) == 2)
    assert all(e["from_preset"] and e["fresh"] for e in embeds(client, agent["id"]))
    start(client, agent["id"])
    assert (home(client, agent["id"]) / ".local" / "bin" / "tool").read_text() == "v1"
    # A copy gets them from the preset again, not a second time from the original.
    copy = paste(client, agent["id"])
    wait_until(lambda: len(embeds(client, copy)) == 2)
    assert len(embeds(client, copy)) == 2

    # A preset file outside the allowed roots is reported, the others still placed.
    bad = client.post(
        "/api/presets", json={"name": "Bad", "files": [{"path": "/etc/hostname"}]}
    ).json()
    other = create_agent(client, "other", preset=bad["id"])
    assert embeds(client, other["id"]) == []


def test_the_options_of_an_embed_can_change(client, host):
    agent = create_agent(client, "dev")
    made = client.post(
        f"/api/agents/{agent['id']}/embeds",
        json={"source_kind": "path", "source": str(host / "gitconfig")},
    ).json()
    changed = client.patch(
        f"/api/embeds/{made['id']}",
        json={"setup": False, "destination": "~/.gitconfig", "fresh": True, "run": "ls"},
    ).json()
    assert (changed["setup"], changed["destination"], changed["fresh"], changed["run"]) == (
        False, "~/.gitconfig", True, "ls",
    )  # fmt: skip
    refused = client.patch(f"/api/embeds/{made['id']}", json={"destination": "/etc/x"})
    assert refused.status_code == 400
