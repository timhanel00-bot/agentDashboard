"""Projects (PLAN.md 11.3): tabs of independent dashboards, scoped in the backend."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from agent_dashboard.app import create_app
from agent_dashboard.config import load_config
from agent_dashboard.store import Store, discover_migrations
from agent_dashboard.testing import create_agent, run_turn, wait_until


def test_fresh_install_opens_in_empty_project_with_its_orchestrator(dashboard_home, monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_AUTO_ORCHESTRATOR", "1")
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        projects = client.get("/api/projects").json()
        assert [p["name"] for p in projects] == ["empty_project"]
        assert projects[0]["effective_runtime"] == "fake"  # terok is absent in tests
        network = client.get("/api/network", params={"project": projects[0]["id"]}).json()
        assert [n["preset"] for n in network["nodes"]] == ["orchestrator"]
        assert network["nodes"][0]["project"] == projects[0]["id"]
        # Start works without touching any setting.
        orchestrator = network["nodes"][0]["id"]
        assert client.post(f"/api/agents/{orchestrator}/start").status_code == 200


def test_new_rename_reorder_delete(client):
    first = client.get("/api/projects").json()[0]
    second = client.post("/api/projects", json={}).json()
    assert second["name"] == "new_project" and second["order"] == 1
    # A blank dashboard with its own orchestrator.
    network = client.get("/api/network", params={"project": second["id"]}).json()
    assert [n["preset"] for n in network["nodes"]] == ["orchestrator"]
    assert client.post("/api/projects", json={}).json()["name"] == "new_project_2"
    renamed = client.patch(f"/api/projects/{second['id']}", json={"name": "  research  "})
    assert renamed.json()["name"] == "research"
    assert client.patch(f"/api/projects/{second['id']}", json={"name": " "}).status_code == 400
    ids = [p["id"] for p in client.get("/api/projects").json()]
    order = client.post("/api/projects/order", json={"ids": list(reversed(ids))}).json()
    assert [p["id"] for p in order] == list(reversed(ids))
    preview = client.get(f"/api/projects/{second['id']}/delete-preview").json()
    assert preview == {"agents": 1, "nodes": 1, "runtime_cleanup": ""}
    removed = client.delete(f"/api/projects/{second['id']}").json()["removed"]
    assert len(removed) == 1
    assert second["id"] not in [p["id"] for p in client.get("/api/projects").json()]
    assert client.get(f"/api/nodes/{removed[0]}").status_code == 404
    assert first["id"] in [p["id"] for p in client.get("/api/projects").json()]


def test_the_last_project_cannot_be_deleted(client):
    only = client.get("/api/projects").json()
    assert len(only) == 1
    assert client.delete(f"/api/projects/{only[0]['id']}").status_code == 400


def test_runtime_is_a_project_setting(client):
    project = client.get("/api/projects").json()[0]
    agent = create_agent(client, "A", runtime=None, project=project["id"])
    assert agent["runtime"] == "fake"
    patched = client.patch(f"/api/projects/{project['id']}", json={"runtime": "fake"}).json()
    assert patched["runtime"] == "fake" and patched["effective_runtime"] == "fake"
    assert (
        client.patch(f"/api/projects/{project['id']}", json={"runtime": "nope"}).status_code == 400
    )
    # No terok here: nothing to adopt, and the fake runtime has no per-project binding.
    assert client.get(f"/api/projects/{project['id']}/binding-targets").json() == []
    response = client.post(f"/api/projects/{project['id']}/binding", json={"target": "x"})
    assert response.status_code == 400


def two_projects(client):
    p1 = client.get("/api/projects").json()[0]["id"]
    p2 = client.post("/api/projects", json={"name": "two"}).json()["id"]
    a = create_agent(client, "Alice", project=p1, options={"manager": True})
    b = create_agent(client, "Bob", project=p2)
    a2 = create_agent(client, "Bob", project=p1)  # the same name in both projects
    return p1, p2, a, b, a2


def test_two_projects_cannot_see_or_message_each_other(client):
    p1, p2, alice, bob, bob1 = two_projects(client)
    n1 = client.get("/api/network", params={"project": p1}).json()
    n2 = client.get("/api/network", params={"project": p2}).json()
    assert {n["name"] for n in n1["nodes"]} == {"Alice", "Bob"}
    assert {n["name"] for n in n2["nodes"]} == {"Bob", "Orchestrator"}
    # A user-drawn channel cannot join projects.
    edge = {"a": {"node": alice["id"]}, "b": {"node": bob["id"]}}
    response = client.post("/api/edges", json=edge)
    assert response.status_code == 400 and "projects" in response.text
    # Stacking or moving across projects is refused.
    assert (
        client.post(f"/api/nodes/{bob['id']}/stack", json={"target": alice["id"]}).status_code
        == 400
    )
    services = client.app.state.services
    router = services.get("messaging")
    # Messages reach running agents only: start both Bobs and Alice.
    for agent in (alice, bob, bob1):
        assert client.post(f"/api/agents/{agent['id']}/start").status_code == 200
    # Alice is a manager: "Bob" is the Bob of her own project, never the other one.
    message = router.send(alice["id"], "Bob", "hi")
    assert message.recipients == [bob1["id"]] and message.project == p1
    # By id she cannot reach the other project's Bob at all.
    with pytest.raises(Exception, match="no channel, agent or group"):
        router.send(alice["id"], bob["id"], "hi")
    # The user writes from a project: names resolve there.
    sent = client.post("/api/messages", json={"target": "Bob", "body": "x", "project": p2}).json()
    assert sent["recipients"] == [bob["id"]] and sent["project"] == p2
    # Message and attention lists are per project.
    assert [m["id"] for m in client.get("/api/messages", params={"project": p2}).json()] == [
        sent["id"]
    ]
    assert sent["id"] not in [
        m["id"] for m in client.get("/api/messages", params={"project": p1}).json()
    ]
    rows = run_turn(client, bob["id"], "block need a key")
    assert rows
    wait_until(lambda: client.get("/api/attention", params={"project": p2}).json())
    assert client.get("/api/attention", params={"project": p1}).json() == []


async def test_anet_state_shows_only_the_own_project(services):
    from agent_dashboard.domain.graph import AgentOptions
    from agent_dashboard.testing import add_agent

    p2 = services.projects.create("two").id
    o = add_agent(services, "O", options=AgentOptions(manager=True))
    t = add_agent(services, "T")
    q = add_agent(services, "Q", project=p2)
    state = services.graph.load()
    doc = services.get("messaging").state_document(state.agent(o.id), state)
    assert [n["name"] for n in doc["scope"]] == ["T"] and "other_projects" not in doc
    services.graph.update_agent(o.id, options=AgentOptions(manager=True, cross_project=True))
    state = services.graph.load()
    doc = services.get("messaging").state_document(state.agent(o.id), state)
    assert [n["name"] for n in doc["scope"]] == ["T"]
    assert doc["other_projects"] == [
        {"id": p2, "name": "two", "nodes": [{"id": q.id, "name": "Q", "kind": "agent", "level": 0}]}
    ]
    assert doc["project"] == {"id": o.project, "name": services.projects.get(o.project).name}
    assert t.project == o.project != p2


def test_shared_folder_is_per_project(client):
    services = client.app.state.services
    p1 = client.get("/api/projects").json()[0]["id"]
    p2 = client.post("/api/projects", json={"name": "two"}).json()["id"]
    shared = services.get("shared")
    a = services.graph.get_agent(create_agent(client, "A", project=p1)["id"])
    b = services.graph.get_agent(create_agent(client, "B", project=p2)["id"])
    root_a, root_b = shared.for_agent(a).root, shared.for_agent(b).root
    assert root_a == services.config.project_dir(p1) / "shared"
    assert root_b == services.config.project_dir(p2) / "shared"
    assert (root_b / "bin" / "anet").is_file()
    client.delete(f"/api/projects/{p2}")
    assert not root_b.exists() and root_a.exists()


# ------------------------------------------------------------------ migration


def _pre_project_migrations() -> dict[str, list[str]]:
    """The schema as it was before projects: no projects table, no project columns."""
    found = discover_migrations()
    found.pop("projects.tables")
    found["messaging.tables"] = found["messaging.tables"][:1]
    found["attention.tables"] = found["attention.tables"][:1]
    return found


def test_old_database_migrates_into_the_first_project(dashboard_home, monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_AUTO_ORCHESTRATOR", "1")
    config = load_config()
    config.ensure_dirs()
    store = Store(config.db_path)
    store.migrate(_pre_project_migrations())
    agent = {
        "id": "orch1", "kind": "agent", "name": "Orchestrator", "parent": "grp1",
        "position": {"x": 1, "y": 2}, "preset": "orchestrator", "runtime": "fake",
        "runtime_options": {"project": "agent-dashboard-test"},
        "options": {"super_mode": True}, "state": "error",
    }  # fmt: skip
    plain = {"id": "rev1", "kind": "agent", "name": "Reviewer", "parent": None, "runtime": "fake"}
    group = {"id": "grp1", "kind": "group", "name": "Group", "parent": None, "skills": []}
    for node in (agent, plain, group):
        store.execute(
            "INSERT INTO nodes(id, kind, parent, data) VALUES(?,?,?,?)",
            [node["id"], node["kind"], node["parent"], json.dumps(node)],
        )
    store.execute(
        "INSERT INTO channels(id, data) VALUES('ch1', ?)", [json.dumps({"id": "ch1", "name": "A"})]
    )
    edge = {
        "id": "e1",
        "channel": "ch1",
        "scope": None,
        "a": {"node": "rev1"},
        "b": {"node": "grp1"},
    }
    store.execute(
        "INSERT INTO edges(id, channel, scope, data) VALUES('e1','ch1',NULL,?)", [json.dumps(edge)]
    )
    message = {"id": "m1", "channel": "ch1", "sender": "user", "recipients": ["rev1"],
               "body": "old", "created_at": "2026-12-01T00:00:00Z"}  # fmt: skip
    store.execute(
        "INSERT INTO messages(id, channel, sender, created_at, data) VALUES('m1','ch1','user',?,?)",
        [message["created_at"], json.dumps(message)],
    )
    store.execute(
        "INSERT INTO attention(id, agent, kind, summary, created_at) "
        "VALUES('at1','orch1','error','old error','2026-12-01T00:00:00Z')"
    )
    store.close()

    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        projects = client.get("/api/projects").json()
        assert [p["name"] for p in projects] == ["Default"]
        project = projects[0]
        # The agents agreed on one terok project: it is adopted, never deleted by us.
        assert project["runtime_binding"] == {
            "target": "agent-dashboard-test", "mode": "adopted", "status": "ready", "detail": "",
            "bridge": False,
        }  # fmt: skip
        network = client.get("/api/network").json()
        assert {n["id"] for n in network["nodes"]} == {"orch1", "rev1", "grp1"}  # nothing added
        assert {n["project"] for n in network["nodes"]} == {project["id"]}
        assert [c["project"] for c in network["channels"]] == [project["id"]]
        assert len(network["edges"]) == 1
        orch = client.get("/api/nodes/orch1").json()
        assert orch["options"]["coordinator"] is True and orch["parent"] == "grp1"
        messages = client.get("/api/messages", params={"project": project["id"]}).json()
        assert [m["body"] for m in messages] == ["old"]
        items = client.get("/api/attention", params={"project": project["id"]}).json()
        assert [i["summary"] for i in items] == ["old error"]
    # A second start changes nothing.
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        assert len(client.get("/api/projects").json()) == 1
        assert len(client.get("/api/network").json()["nodes"]) == 3
