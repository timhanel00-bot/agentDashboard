"""Where bridges are offered, and what closes when that changes (bridge/registry.py)."""

from __future__ import annotations

import asyncio
import json

import pytest

from agent_dashboard.bridge import feature
from agent_dashboard.bridge.registry import BridgeRegistry
from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.domain.projects import RuntimeBinding

from .test_bridge import make_env, put_offer


@pytest.fixture
def net(client, tmp_path):
    """project P: group G (task A, group H (task B)) and task C; nothing is offered."""
    services, terok, gateway = make_env(client, tmp_path, offered=False)
    project = client.get("/api/projects").json()[0]["id"]
    services.projects.set_binding(project, RuntimeBinding(bridge=True))
    nodes = [
        GroupNode(id="G", name="G", project=project),
        GroupNode(id="H", name="H", project=project, parent="G"),
        AgentNode(id="A", name="A", project=project, parent="G", runtime="terok"),
        AgentNode(id="A2", name="A2", project=project, parent="G", runtime="terok"),
        AgentNode(id="B", name="B", project=project, parent="H", runtime="terok"),
        AgentNode(id="B2", name="B2", project=project, parent="H", runtime="terok"),
        AgentNode(id="C", name="C", project=project, runtime="terok"),
    ]
    services.graph.mutate(lambda s: [s.add_node(n) for n in nodes])
    for node in nodes:
        terok.tasks[node.id] = {"project": "p", "task_id": node.id, "container": node.id}
    return services, gateway, project


def hal(client) -> dict:
    return next(b for b in client.get("/api/bridges").json() if b["id"] == "hal")


def scopes(client) -> dict[str, list[str]]:
    """scope -> excluded, as the registry shows them."""
    return {o["scope"]["scope"]: [e["scope"] for e in o["excluded"]] for o in hal(client)["offers"]}


def offered(client, *nodes) -> list[str]:
    found = []
    for node in nodes:
        data = client.get("/api/bridge/scope", params={"scope": f"node:{node}"}).json()
        if next(b for b in data["bridges"] if b["id"] == "hal")["offered"]:
            found.append(node)
    return found


def test_the_nearest_scope_decides(client, net):
    _services, _gateway, project = net
    assert offered(client, "A", "B", "C") == [] and scopes(client) == {}
    put_offer(client, "hal", f"project:{project}", True)
    assert offered(client, "G", "A", "H", "B", "C") == ["G", "A", "H", "B", "C"]
    put_offer(client, "hal", "node:B", False)
    put_offer(client, "hal", "node:G", False)
    # Excluded scopes are listed under the offer they are left out of, highest first; B is
    # left out with its group already.
    assert scopes(client) == {f"project:{project}": ["node:G"]}
    put_offer(client, "hal", "node:C", False)
    put_offer(client, "hal", "node:B", True)  # a task inside an excluded group
    assert scopes(client) == {f"project:{project}": ["node:C", "node:G"], "node:B": []}
    assert offered(client, "A", "B", "C") == ["B"]
    tree = client.get("/api/bridges/hal/scopes").json()
    assert [(t["scope"]["name"], t["level"], t["offered"]) for t in tree[2:]] == [
        ("G", 2, False),
        ("H", 3, False),
        ("B", 4, True),
        ("B2", 4, False),
        ("A", 3, False),
        ("A2", 3, False),
        ("C", 2, False),
    ]
    data = client.get("/api/bridge/scope", params={"scope": "node:A"}).json()
    origin = next(b for b in data["bridges"] if b["id"] == "hal")["origin"]
    assert (origin["kind"], origin["name"]) == ("group", "G")


def test_a_project_and_its_group_never_both_offer_a_bridge(client, net):
    _services, _gateway, project = net
    put_offer(client, "hal", "node:G", True)
    assert scopes(client) == {"node:G": []}
    put_offer(client, "hal", f"project:{project}", True)
    assert scopes(client) == {f"project:{project}": []}
    put_offer(client, "hal", "node:G", True)  # says what it inherits: nothing to store
    put_offer(client, "hal", "dashboard", True)
    assert scopes(client) == {"dashboard": []}


def test_an_offer_opens_nothing_and_a_bridge_not_offered_cannot_be_opened(client, net):
    services, gateway, _project = net
    path = "/api/agents/A/bridge/hal/open"
    r = client.post(path)
    assert r.status_code == 409 and "not offered" in r.text
    put_offer(client, "hal", "dashboard", True)
    assert services.graph.get_agent("A").bridge_targets == [] and gateway.enrolled() == []
    assert client.post(path).status_code == 200
    services.graph.update_agent("B", bridge_targets=["hal"])  # switched on, never connected
    tasks = [(t["name"], t["state"], t["active"]) for t in hal(client)["open"]]
    assert tasks == [("A", "Open", True), ("B", "Unknown", False)]


def test_leaving_a_scope_out_closes_after_a_confirmation(client, net):
    services, gateway, project = net
    put_offer(client, "hal", "dashboard", True)
    for node in ("A", "B", "C"):
        client.post(f"/api/agents/{node}/bridge/hal/open")
    r = put_offer(client, "hal", "node:G", False, confirm=False)
    assert r.status_code == 409 and '"needs_confirm":true' in r.text
    assert "hal for A, hal for B:" in r.text and len(gateway.enrolled()) == 3
    assert scopes(client) == {"dashboard": []}
    assert put_offer(client, "hal", "node:G", False).status_code == 200
    assert [t["agent"] for t in hal(client)["open"]] == ["C"] and len(gateway.enrolled()) == 1
    data = client.get("/api/bridge/scope", params={"scope": f"project:{project}"}).json()
    assert [t["agent"] for t in data["bridges"][0]["open"]] == ["C"]


@pytest.mark.parametrize("how", ["move", "cut", "stack"])
def test_moving_a_task_out_of_a_scope_closes_after_a_confirmation(client, net, how):
    services, gateway, _project = net
    put_offer(client, "hal", "node:G", True)
    client.post("/api/agents/A/bridge/hal/open")
    path, body = {
        "move": ("/api/nodes/A/move", {"parent": None}),
        "cut": ("/api/nodes/paste", {"nodes": ["A"], "mode": "cut", "parent": None}),
        "stack": ("/api/nodes/A/stack", {"target": "C"}),
    }[how]
    r = client.post(path, json=body)
    assert r.status_code == 409 and "hal for A" in r.text
    assert services.graph.get_agent("A").parent == "G" and gateway.enrolled()
    # Inside the scope nothing is lost, so nothing is asked.
    assert client.post("/api/nodes/A/move", json={"parent": "H"}).status_code == 200
    assert gateway.enrolled()
    assert client.post(path, json={**body, "close_bridges": True}).status_code == 200
    assert gateway.enrolled() == [] and services.graph.get_agent("A").bridge_targets == []


def test_a_task_moved_by_an_agent_loses_the_bridge_too(client, net):
    services, gateway, _project = net
    put_offer(client, "hal", "node:G", True)
    client.post("/api/agents/A/bridge/hal/open")
    services.graph.mutate(lambda s: s.move("A", None))
    asyncio.run(services.get("bridge").poll_once())
    assert gateway.enrolled() == []


def test_new_tasks_start_closed_with_what_their_scope_offers(client, net):
    services, gateway, project = net
    put_offer(client, "hal", "node:G", True)

    def create(**fields):
        body = {"kind": "agent", "name": "n", "runtime": "terok", "project": project, **fields}
        r = client.post("/api/nodes", json=body)
        assert r.status_code == 201, r.text
        assert r.json()["bridge_targets"] == []
        return r.json()["id"]

    inside, outside = create(parent="G"), create()
    assert offered(client, inside, outside) == [inside]
    # The create dialog's own choice: exactly these.
    without, own = create(parent="G", bridges=[]), create(bridges=["hal"])
    assert offered(client, without, own) == [own]
    assert scopes(client) == {"node:G": [f"node:{without}"], f"node:{own}": []}
    assert gateway.enrolled() == []


def test_copies_take_the_offers_over_but_start_closed(client, net):
    services, gateway, _project = net
    put_offer(client, "hal", "node:G", True)
    put_offer(client, "hal", "node:H", False)
    client.post("/api/agents/A/bridge/hal/open")
    r = client.post("/api/nodes/paste", json={"nodes": ["G"], "parent": None})
    assert r.status_code == 200, r.text
    copy = r.json()["nodes"][0]["id"]
    state = services.graph.load()
    assert len(scopes(client)[f"node:{copy}"]) == 1
    made = {state.nodes[n].name: n for n in state.descendant_agents(copy)}
    assert offered(client, made["A"], made["B"]) == [made["A"]]
    assert all(state.nodes[n].bridge_targets == [] for n in made.values())


def test_deleted_scopes_go(client, net):
    services, _gateway, _project = net
    put_offer(client, "hal", "node:G", True)
    assert client.delete("/api/nodes/G").status_code == 200
    assert scopes(client) == {}
    asyncio.run(services.get("bridge").reconcile())
    assert services.store.query("SELECT * FROM bridge_offers") == []
    assert put_offer(client, "hal", "node:G", True).status_code == 404
    assert put_offer(client, "nowhere", "dashboard", True).status_code == 404


def test_offering_gives_projects_the_client_after_a_confirmation(client, net):
    services, _gateway, project = net
    services.projects.set_binding(project, RuntimeBinding())
    given = []

    async def set_bridge(project_id, enabled, agent_id=None):
        given.append((project_id, enabled))

    services.get("bridge").set_project_bridge = set_bridge
    r = put_offer(client, "hal", "node:C", True, confirm=False)
    assert r.status_code == 409 and "network access" in r.text and given == []
    assert put_offer(client, "hal", "node:C", True).status_code == 200
    assert given == [(project, True)]


def test_a_terminal_in_the_bridge_container(client, net, monkeypatch):
    services, gateway, _project = net
    launched = []

    async def open_terminal(title, failure, *command):
        launched.append(command)

    monkeypatch.setattr(feature, "open_command_terminal", open_terminal)
    path = "/api/bridges/hal/open-terminal"
    gateway.routes["hal"]["local_port"] = 31000
    assert client.post(path).status_code == 409  # no key for the container is configured
    text = gateway.files.config.read_text()
    key = 'client_key = "/gw/container_key"\n'
    gateway.files.config.write_text(text.replace("[targets.hal]\n", f"[targets.hal]\n{key}"))
    services.get("bridge")._info = None
    assert client.post(path).status_code == 204
    (command,) = launched
    assert command[0] == "ssh" and command[-1] == "ubuntu@127.0.0.1"
    assert command[1:7] == ("-F", "/dev/null", "-p", "31000", "-i", "/gw/container_key")
    assert "IdentitiesOnly=yes" in command and "IdentityAgent=none" in command
    assert client.post("/api/bridges/none/open-terminal").status_code == 404


def test_what_was_ticked_before_the_registry(client, net):
    """Defaults become offers, ticked agents keep exactly what they had open."""
    services, _gateway, project = net
    store = services.store
    store.execute("DELETE FROM settings WHERE key='bridge-registry'")
    store.execute(
        "INSERT INTO settings(key, data) VALUES('general', ?)",
        [json.dumps({"bridge_targets": ["rosi"]})],
    )
    row = json.loads(store.query_one("SELECT data FROM projects")["data"])
    row["settings"]["bridge_targets"] = ["hal"]
    store.execute("UPDATE projects SET data=?", [json.dumps(row)])
    for agent, ticked in (("A", ["hal"]), ("C", ["rosi"])):
        services.graph.update_agent(agent, bridge_targets=ticked)
    registry = BridgeRegistry(store)
    for _ in range(2):  # the second run changes nothing
        registry.migrate(services.graph.load(), services.projects.names())
        offers = services.get("bridge").offers()
        assert offers.entries == {
            "hal": {f"project:{project}": True},
            "rosi": {"dashboard": True, f"project:{project}": False, "node:C": True},
        }
    asyncio.run(services.get("bridge").reconcile())
    assert services.graph.get_agent("A").bridge_targets == ["hal"]
    assert services.graph.get_agent("C").bridge_targets == ["rosi"]
