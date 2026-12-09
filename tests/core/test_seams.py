"""Seams between packages: what every feature holds about a node goes when the node goes."""

from __future__ import annotations

from agent_dashboard.testing import create_agent, run_turn, wait_until


def test_deleting_a_group_clears_every_feature_state(client):
    services = client.app.state.services
    group = client.post(
        "/api/nodes", json={"kind": "group", "name": "team", "skills": ["network-messaging"]}
    ).json()
    a = create_agent(client, "a", parent=group["id"], options={"wake_interval_s": 1})
    b = create_agent(client, "b", parent=group["id"])
    edge = client.post(
        "/api/edges", json={"scope": group["id"], "a": {"node": a["id"]}, "b": {"node": b["id"]}}
    ).json()
    assert client.post(f"/api/agents/{a['id']}/start").status_code == 200

    # An attention item, a queued prompt behind a running turn, a message queued for b (never
    # started), and an uploaded file embedded into the group.
    run_turn(client, a["id"], "block need a key")
    assert [i["agent"] for i in client.get("/api/attention").json()] == [a["id"]]
    client.post(f"/api/agents/{a['id']}/prompt", json={"text": "sleep 5"})
    client.post(f"/api/agents/{a['id']}/prompt", json={"text": "later"})
    wait_until(lambda: services.sessions.queue(a["id"]))
    sent = client.post("/api/messages", json={"target": edge["channel"], "body": "hi"}).json()
    assert sent["delivery"][b["id"]] == "queued"
    upload = client.post(
        "/api/uploads", files=[("files", ("n.txt", b"n"))], data={"paths": ["n.txt"]}
    ).json()[0]
    embed = client.post(
        f"/api/groups/{group['id']}/embeds",
        json={"source_kind": "upload", "source": upload["id"], "mode": "copy"},
    )
    assert embed.status_code in (200, 201), embed.text

    assert client.delete(f"/api/nodes/{group['id']}").status_code == 200

    assert not services.sessions.is_running(a["id"])
    assert services.sessions.queue(a["id"]) == []
    assert client.get("/api/attention").json() == []
    message = client.get(f"/api/messages/{sent['id']}").json()
    assert message["delivery"][b["id"]] == "failed"
    assert services.store.query("SELECT id FROM embeds") == []
    assert services.store.query("SELECT embed FROM embed_placements") == []
    assert client.get("/api/network").json()["channels"] == []
    wake = services.extras["_messaging_wake"]
    wake.tick()
    assert a["id"] not in wake._since
