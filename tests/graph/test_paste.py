"""Copy, cut and paste of nodes (PLAN.md 11.12)."""


def _agent(client, name, **extra):
    body = {"kind": "agent", "name": name, "runtime": "fake", **extra}
    return client.post("/api/nodes", json=body).json()["id"]


def test_copy_group_then_cut_paste(client, app):
    x = _agent(client, "Worker", role_instructions="review", options={"coordinator": True})
    y = _agent(client, "Helper", model="opus")
    edge = client.post("/api/edges", json={"a": {"node": x}, "b": {"node": y}}).json()
    group = client.post(f"/api/nodes/{x}/stack", json={"target": y}).json()["group"]
    app.state.services.graph.update_agent(
        x, state="idle", session_id="s-1", runtime_ref="t-1", error="e"
    )

    pasted = client.post(
        "/api/nodes/paste", json={"nodes": [group], "position": {"x": 900, "y": 0}}
    ).json()["nodes"]
    assert len(pasted) == 1
    copy = pasted[0]
    assert copy["kind"] == "group" and copy["id"] != group and copy["name"] == "Group 2"

    network = client.get("/api/network").json()
    members = [n for n in network["nodes"] if n["parent"] == copy["id"]]
    assert sorted(m["name"] for m in members) == ["Helper", "Worker"]
    worker = next(m for m in members if m["name"] == "Worker")
    assert worker["id"] not in (x, y)
    assert worker["role_instructions"] == "review" and worker["options"]["coordinator"]
    assert worker["state"] == "created"
    assert worker["session_id"] is None and worker["runtime_ref"] is None
    assert worker["error"] is None
    assert next(m for m in members if m["name"] == "Helper")["model"] == "opus"
    inner = [e for e in network["edges"] if e["scope"] == copy["id"]]
    assert len(inner) == 1 and inner[0]["channel"] != edge["channel"]
    assert {inner[0]["a"]["node"], inner[0]["b"]["node"]} == {m["id"] for m in members}
    assert len(network["channels"]) == 2

    # A copy of one member pasted at the top level gets a free name.
    again = client.post("/api/nodes/paste", json={"nodes": [x], "parent": None}).json()
    assert again["nodes"][0]["name"] == "Worker"

    # Cut and paste moves the originals: same ids, session kept.
    moved = client.post(
        "/api/nodes/paste",
        json={"nodes": [x], "mode": "cut", "parent": copy["id"], "position": {"x": 5, "y": 5}},
    ).json()["nodes"]
    assert moved[0]["id"] == x and moved[0]["parent"] == copy["id"]
    assert moved[0]["session_id"] == "s-1"

    # A cut is never pasted into another project.
    other = client.post("/api/projects", json={"name": "Other"}).json()
    refused = client.post(
        "/api/nodes/paste", json={"nodes": [y], "mode": "cut", "project": other["id"]}
    )
    assert refused.status_code == 400 and "project" in refused.json()["detail"]
