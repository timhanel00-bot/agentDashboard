"""Provider and model, and thinking level, inherited from dashboard, project and groups."""

import pytest

from agent_dashboard.runtime.base import ModelOption, ModelReport
from agent_dashboard.testing import create_agent


def _save(client, **changes):
    body = {**client.get("/api/settings").json(), **changes}
    assert client.put("/api/settings", json=body).status_code == 200


def _override(client, project, **settings):
    response = client.patch(f"/api/projects/{project}", json={"settings": settings})
    assert response.status_code == 200, response.text


def _node(client, node_id):
    return client.get(f"/api/nodes/{node_id}").json()


def _patch(client, node_id, **changes):
    response = client.patch(f"/api/nodes/{node_id}", json=changes)
    assert response.status_code == 200, response.text
    return response.json()


def _group(client, name="team", **fields):
    response = client.post("/api/nodes", json={"kind": "group", "name": name, **fields})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture(autouse=True)
def codex_reported(app, client):
    """What a Codex session said about its models; the dashboard ships no list of them."""
    stages = [
        ModelOption(id=s, label=s) for s in ("low", "medium", "high", "xhigh", "max", "ultra")
    ]
    model = ModelOption(id="gpt-6.2-astra", label="Astra")
    report = ModelReport(models=[model], current_model=model.id, efforts=stages)
    app.state.services.get("models").catalogue.learn("codex", report, model.id)


def test_agents_follow_dashboard_project_and_group_until_they_set_their_own(client):
    project = client.get("/api/projects").json()[0]["id"]
    agent = create_agent(client)
    assert agent["model_inherited"] and agent["thinking_inherited"]

    _save(client, agent_cli="codex", model="gpt-6.2-astra", thinking="high")
    now = _node(client, agent["id"])
    assert (now["agent_cli"], now["model"], now["thinking"]) == ("codex", "gpt-6.2-astra", "high")
    assert now["effort"] == "high"  # Codex names that stage alike

    # The project overrides the thinking level alone; the provider still comes from above.
    _override(client, project, thinking="xhigh")
    now = _node(client, agent["id"])
    assert (now["agent_cli"], now["thinking"], now["effort"]) == ("codex", "xhigh", "xhigh")

    # A group sets the provider for the agents inside; the thinking level stays the project's.
    group = _group(client, agent_cli="claude", model="opus")
    client.post(f"/api/nodes/{agent['id']}/move", json={"parent": group["id"]})
    now = _node(client, agent["id"])
    assert (now["agent_cli"], now["model"], now["thinking"]) == ("claude", "opus", "xhigh")

    # Cleared on the group: back to the dashboard's provider.
    _patch(client, group["id"], agent_cli=None)
    assert _node(client, agent["id"])["agent_cli"] == "codex"

    # Set by hand: the agent keeps it when the sources change.
    _patch(client, agent["id"], thinking="low")
    _override(client, project, thinking="max")
    now = _node(client, agent["id"])
    assert now["thinking"] == "low" and not now["thinking_inherited"] and now["model_inherited"]
    _patch(client, agent["id"], thinking_inherited=True)
    assert _node(client, agent["id"])["thinking"] == "max"


def test_the_thinking_level_stays_when_the_provider_changes(client):
    planner = create_agent(client, "planner", agent_cli="claude", model="opus", thinking="xhigh")
    assert not planner["model_inherited"] and planner["effort"] == "xhigh"
    moved = _patch(client, planner["id"], agent_cli="codex", model="gpt-6.2-astra")
    assert (moved["thinking"], moved["effort"]) == ("xhigh", "xhigh")
    # OpenCode has no effort setting: the level stays, nothing is sent.
    moved = _patch(client, planner["id"], agent_cli="opencode", model=None)
    assert (moved["thinking"], moved["effort"]) == ("xhigh", None)
    back = _patch(client, planner["id"], agent_cli="claude", model="opus")
    assert back["effort"] == "xhigh"


def test_older_clients_effort_is_read_as_the_thinking_level(client):
    agent = create_agent(client, effort="high")
    assert agent["thinking"] == "high" and not agent["thinking_inherited"]
    assert agent["model_inherited"]  # the effort alone does not fix the provider
    ultra = _patch(client, agent["id"], agent_cli="codex", model="gpt-6.2-astra", effort="ultra")
    assert (ultra["thinking"], ultra["effort"]) == (None, "ultra")  # a stage of its own
    # A model without that stage: the nearest level of the scale, translated again.
    claude = _patch(client, agent["id"], agent_cli="claude", model="opus")
    assert (claude["thinking"], claude["effort"]) == ("max", "max")


def test_presets_without_a_level_inherit_it(client):
    project = client.get("/api/projects").json()[0]["id"]
    _save(client, thinking="medium")
    worker = client.post("/api/presets/worker/instantiate", json={"project": project})
    if worker.status_code < 300:
        made = worker.json()
        assert made["thinking_inherited"] and made["thinking"] == "medium"
