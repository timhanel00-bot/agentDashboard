"""Skill levels (PLAN.md 11.3): shared (every project), project, group and task."""

from __future__ import annotations

from agent_dashboard.testing import create_agent, shared_root, wait_until


def sources_of(client, node_id):
    return {
        e["name"]: [(s["kind"], s["name"]) for s in e["sources"]]
        for e in client.get(f"/api/effective-skills/{node_id}").json()
    }


def test_four_levels_with_sources(client):
    pid = client.get("/api/projects").json()[0]["id"]
    other = client.post("/api/projects", json={"name": "other"}).json()
    group = client.post("/api/nodes", json={"kind": "group", "name": "G", "skills": []}).json()
    a = create_agent(client, "a", parent=group["id"], skills=["skill-authoring"])
    b = create_agent(client, "b", project=other["id"])
    client.patch(f"/api/nodes/{group['id']}", json={"skills": ["network-coordination"]})
    assert client.put(
        f"/api/skill-levels/project/{pid}", json={"skills": ["network-management"]}
    ).json() == {"skills": ["network-management"]}
    client.put("/api/skill-levels/shared", json={"skills": ["network-broadcast"]})

    a_sources = sources_of(client, a["id"])
    assert a_sources["skill-authoring"] == [("agent", "a")]
    assert a_sources["network-coordination"] == [("group", "G")]
    assert a_sources["network-management"] == [("project", "empty_project")]
    assert a_sources["network-broadcast"] == [("shared", "every project")]
    assert a_sources["network-messaging"] == [("network", "every agent")]
    b_sources = sources_of(client, b["id"])
    assert "network-management" not in b_sources  # another project
    assert b_sources["network-broadcast"] == [("shared", "every project")]
    # A group shows what all its members get from above too.
    assert sources_of(client, group["id"])["network-management"] == [("project", "empty_project")]
    usage = client.get("/api/skills/network-broadcast/usage").json()
    assert {"kind": "shared", "id": "shared", "name": "every project", "direct": True} in usage
    # The agent's view in the shared folder follows (published asynchronously).
    view = shared_root(client.app.state.services) / "agents" / a["id"] / "skills"
    wait_until(lambda: view.is_dir() and (view / "network-management").is_symlink())
    wait_until(lambda: (view / "network-broadcast").is_symlink())


def test_level_validation_and_project_deletion(client):
    other = client.post("/api/projects", json={"name": "other"}).json()
    assert client.put("/api/skill-levels/shared", json={"skills": ["../x"]}).status_code == 400
    assert client.get("/api/skill-levels/project/nope").status_code == 404
    client.put(f"/api/skill-levels/project/{other['id']}", json={"skills": ["a", "a", "b"]})
    assert client.get(f"/api/skill-levels/project/{other['id']}").json() == {"skills": ["a", "b"]}
    client.delete(f"/api/projects/{other['id']}", params={"confirm": True})
    rows = client.app.state.services.store.query("SELECT scope FROM skill_levels")
    assert all(other["id"] not in r["scope"] for r in rows)
