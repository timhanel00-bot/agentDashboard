from agent_dashboard.testing import create_agent


def test_create_patch_and_network(client):
    agent = create_agent(client, "worker", position={"x": 10, "y": 20})
    assert agent["kind"] == "agent" and agent["state"] == "created"
    assert agent["runtime"] == "fake"
    group = client.post("/api/nodes", json={"kind": "group", "name": "team"}).json()
    patched = client.patch(
        f"/api/nodes/{agent['id']}", json={"name": "renamed", "options": {"super_mode": True}}
    ).json()
    # The legacy name migrates to the coordinator option and is not returned.
    assert patched["name"] == "renamed" and patched["options"]["coordinator"] is True
    assert "super_mode" not in patched["options"]
    assert client.patch(f"/api/nodes/{group['id']}", json={"unrestricted": True}).status_code == 400
    net = client.get("/api/network").json()
    assert {n["id"] for n in net["nodes"]} == {agent["id"], group["id"]}
    assert net["levels"] == {agent["id"]: 0, group["id"]: 0}


def test_default_runtime_falls_back_to_fake(client):
    node = client.post("/api/nodes", json={"kind": "agent", "name": "a"}).json()
    assert node["runtime"] == "fake"
    bad = client.post("/api/nodes", json={"kind": "agent", "name": "a", "runtime": "nope"})
    assert bad.status_code == 400


def test_unrestricted_default_allows_explicit_override(client, app):
    app.state.services.config.default_unrestricted = True
    assert create_agent(client, "inherits")["unrestricted"] is True
    assert create_agent(client, "restricted", unrestricted=False)["unrestricted"] is False


def test_edges_stack_move_and_ports(client):
    x, y, z = (create_agent(client, n)["id"] for n in "xyz")
    edge = client.post("/api/edges", json={"a": {"node": x}, "b": {"node": z}}).json()
    channel = edge["channel"]
    group = client.post(f"/api/nodes/{x}/stack", json={"target": y}).json()["group"]
    ports = client.get(f"/api/groups/{group}/ports").json()
    assert [(p["channel"], p["connected"]) for p in ports] == [(channel, True)]
    assert sorted(client.get(f"/api/channels/{channel}/members").json()) == sorted([x, z])
    net = client.get("/api/network").json()
    assert net["levels"][x] == 1
    assert len(net["ports"]) == 1
    moved = client.post(f"/api/nodes/{x}/move", json={"parent": None}).json()
    assert moved["parent"] is None
    net = client.get("/api/network").json()
    assert group not in {n["id"] for n in net["nodes"]}  # dissolved
    assert sorted(client.get(f"/api/channels/{channel}/members").json()) == sorted([x, z])


def test_invalid_edge_and_unknown_ids(client):
    x = create_agent(client, "x")["id"]
    assert client.post("/api/edges", json={"a": {"node": x}, "b": {"node": x}}).status_code == 400
    assert client.get("/api/nodes/nope").status_code == 404
    assert client.delete("/api/edges/nope").status_code == 404


def test_delete_edge_and_rename_channel(client):
    x, y = (create_agent(client, n)["id"] for n in "xy")
    edge = client.post(
        "/api/edges", json={"a": {"node": x}, "b": {"node": y}, "name": "ops"}
    ).json()
    channel = client.patch(f"/api/channels/{edge['channel']}", json={"name": "ops2"}).json()
    assert channel["name"] == "ops2"
    assert client.delete(f"/api/edges/{edge['id']}").status_code == 204
    net = client.get("/api/network").json()
    assert net["edges"] == [] and net["channels"] == []


def test_delete_group_removes_members_and_runtime(client, app):
    x, y = (create_agent(client, n)["id"] for n in "xy")
    group = client.post(f"/api/nodes/{x}/stack", json={"target": y}).json()["group"]
    client.post(f"/api/agents/{x}/start")
    fake = app.state.services.runtimes.get("fake")
    assert x in fake.running
    removed = client.delete(f"/api/nodes/{group}").json()["removed"]
    assert set(removed) == {group, x, y}
    assert x not in fake.running and x not in fake.created
    assert client.get("/api/network").json()["nodes"] == []


def test_runtime_cannot_change_once_the_task_exists(client):
    """Finding 11: the old runtime_ref would stay (new runtime never creates its task, the old
    task leaks). Before the first start the runtime may still change."""
    node = client.post("/api/nodes", json={"kind": "agent", "name": "a", "runtime": "fake"}).json()
    ok = client.patch(f"/api/nodes/{node['id']}", json={"runtime": "fake", "name": "b"})
    assert ok.status_code == 200
    assert client.post(f"/api/agents/{node['id']}/start").status_code == 200
    assert client.post(f"/api/agents/{node['id']}/stop").status_code == 200
    services = client.app.state.services

    class Other:
        name = "other"

    services.runtimes._runtimes["other"] = Other()  # any registered name will do
    response = client.patch(f"/api/nodes/{node['id']}", json={"runtime": "other"})
    assert response.status_code == 400
    assert "already has" in response.text
    after = client.get(f"/api/nodes/{node['id']}").json()
    assert after["runtime"] == "fake" and after["runtime_ref"]


def test_delete_purges_records_and_keeps_node_when_cleanup_fails(client, app):
    """A deleted agent leaves nothing behind; a runtime delete that fails keeps the node so
    deleting it again retries (no orphaned container)."""
    from agent_dashboard.runtime import RuntimeFailure

    services = app.state.services
    x, y = (create_agent(client, n)["id"] for n in "xy")
    for agent in (x, y):
        client.post(f"/api/agents/{agent}/start")
        services.store.execute(
            "INSERT INTO transcript (agent, session_id, ts, kind, data) "
            "VALUES (?, 's', 't', 'k', '{}')",
            [agent],
        )
    fake = services.runtimes.get("fake")
    original = fake.delete

    async def broken(agent):
        raise RuntimeFailure("container still there")

    fake.delete = broken
    answer = client.delete(f"/api/nodes/{y}")
    assert answer.status_code == 409 and "container still there" in answer.text
    assert y in {n["id"] for n in client.get("/api/network").json()["nodes"]}
    fake.delete = original

    assert client.delete(f"/api/nodes/{x}").status_code == 200
    rows = services.store.query("SELECT agent FROM transcript")
    assert [r["agent"] for r in rows] == [y]


def test_joining_two_ports_merges_their_channels(client):
    """Two channels into one group show as two ports; joining them leaves one channel and one
    port, with every member still reached and the history moved."""
    o, r, x, y = (create_agent(client, n)["id"] for n in ("o", "r", "x", "y"))
    group = client.post(f"/api/nodes/{x}/stack", json={"target": y}).json()["group"]
    a = client.post("/api/edges", json={"a": {"node": o}, "b": {"node": group}}).json()
    b = client.post("/api/edges", json={"a": {"node": r}, "b": {"node": group}}).json()
    for channel in (a["channel"], b["channel"]):
        for member in (x, y):
            client.post(
                "/api/edges",
                json={"scope": group, "a": {"port": channel}, "b": {"node": member}},
            )
    same = client.post(f"/api/channels/{a['channel']}/merge", json={"channel": a["channel"]})
    assert same.status_code == 400
    merged = client.post(f"/api/channels/{a['channel']}/merge", json={"channel": b["channel"]})
    assert merged.status_code == 200
    net = client.get("/api/network").json()
    assert [c["id"] for c in net["channels"]] == [a["channel"]]
    inner = [e for e in net["edges"] if e["scope"] == group]
    assert len(inner) == 2 and all(e["a"] == {"port": a["channel"]} for e in inner)
    outer = {e["a"]["node"] for e in net["edges"] if e["scope"] is None}
    assert outer == {o, r}
