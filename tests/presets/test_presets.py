"""Preset loading, user overrides, the instantiate endpoint and the automatic orchestrator."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent_dashboard.app import create_app
from agent_dashboard.capabilities import CAPABILITIES
from agent_dashboard.capabilities.registry import MANAGER_CAPABILITIES
from agent_dashboard.presets.loader import BUILTIN_PRESETS, PresetLibrary
from agent_dashboard.skills.service import ROLE_SKILLS

BUILTIN = {
    "manager",
    "coordinator",
    "orchestrator",
    "plumber",
    "skill-manager",
    "reviewer",
    "ci-fix",
    "benchmark",
    "reporter",
    "worker",
    "repo-controller",
    "bridge-operator",
}


def test_builtin_presets_match_the_plan(tmp_path):
    library = PresetLibrary(tmp_path / "none")
    presets = {p.id: p for p in library.all()}
    assert set(presets) == BUILTIN and not library.errors
    # The orchestrator is a manager at level 0 (PLAN.md 11.6); the role brings the rest.
    assert presets["orchestrator"].capabilities == ["attention.manage"]
    assert presets["orchestrator"].manager
    assert presets["manager"].manager and not presets["manager"].capabilities
    assert presets["coordinator"].coordinator and not presets["coordinator"].manager
    assert not presets["coordinator"].capabilities
    assert set(presets["plumber"].capabilities) == {
        "network.read",
        "agents.configure",
        "skills.read",
        "skills.write",
        "channels.manage",
    }
    assert set(presets["skill-manager"].capabilities) == {
        "network.read",
        "transcripts.read",
        "skills.read",
        "skills.write",
    }
    assert presets["skill-manager"].wake_interval_s == 900
    assert presets["skill-manager"].wake_prompt.strip()
    assert set(presets["reporter"].capabilities) == {
        "network.read",
        "attention.manage",
        "transcripts.read",
        "tasks.observe",
    }
    assert "task-board" in presets["reporter"].skills
    assert presets["reporter"].wake_interval_s > 0
    assert presets["repo-controller"].capabilities == ["repos.manage"]
    # The only preset with bridges.spawn; the user decides on it at creation. Skill, timer and
    # capabilities are starting values that every agent's settings have.
    operator = presets["bridge-operator"]
    assert operator.capabilities == [
        "bridges.inspect",
        "bridges.manage",
        "bridges.spawn",
        "messages.scope",
        "network.read",
    ]
    assert "compute-sharing" in operator.skills
    assert operator.wake_interval_s == 900 and operator.wake_for_bridges
    assert [p for p in presets.values() if "bridges.spawn" in p.capabilities] == [
        presets["bridge-operator"]
    ]
    # CI fix reads CI and hands work to plain workers. It publishes only without a RepoController.
    assert presets["ci-fix"].capabilities == ["channels.manage", "repos.manage", "tasks.spawn"]
    assert presets["ci-fix"].spawns == ["worker"]
    for pid in ("reviewer", "benchmark", "worker"):
        assert presets[pid].capabilities == []
    for preset in presets.values():
        assert set(preset.capabilities) <= set(CAPABILITIES)
        assert len(preset.instructions) > 1500, f"{preset.id} instructions are too thin"
        assert "network-messaging" in preset.skills


def test_user_preset_overrides_builtin_and_bad_ones_are_reported(tmp_path):
    user = tmp_path / "presets"
    (user / "worker").mkdir(parents=True)
    (user / "worker" / "preset.yml").write_text("name: My worker\nicon: hammer\n")
    (user / "worker" / "instructions.md").write_text("custom")
    (user / "broken").mkdir()
    (user / "broken" / "preset.yml").write_text("name: x\ncapabilities: [root.everything]\n")
    (user / "extra").mkdir()
    (user / "extra" / "preset.yml").write_text("name: Extra\nunknown_key: 1\n")
    library = PresetLibrary(user, BUILTIN_PRESETS)
    presets = {p.id: p for p in library.all()}
    assert presets["worker"].name == "My worker"
    assert presets["worker"].source == "user" and presets["worker"].overrides_builtin
    assert presets["worker"].instructions == "custom"
    assert "broken" not in presets and "extra" not in presets
    assert "root.everything" in library.errors["user:broken"]
    assert "unknown_key" in library.errors["user:extra"]


def test_list_and_instantiate(client):
    presets = client.get("/api/presets").json()
    assert {p["id"] for p in presets} == BUILTIN
    assert all(p["icon"] and p["colour"] for p in presets)
    group = client.post("/api/nodes", json={"kind": "group", "name": "team"}).json()
    response = client.post(
        "/api/presets/reviewer/instantiate",
        json={"position": {"x": 10, "y": 20}, "parent": group["id"], "runtime": "fake"},
    )
    assert response.status_code == 201, response.text
    node = response.json()
    assert node["preset"] == "reviewer" and node["parent"] == group["id"]
    assert node["position"] == {"x": 10, "y": 20} and node["name"] == "Reviewer"
    assert "evidence" in node["role_instructions"].lower()
    again = client.post("/api/presets/reviewer/instantiate", json={"runtime": "fake"}).json()
    assert again["name"] == "Reviewer 2"
    sm = client.post("/api/presets/skill-manager/instantiate", json={"runtime": "fake"}).json()
    assert sm["options"]["wake_interval_s"] == 900 and "skills.write" in sm["capabilities"]
    assert client.post("/api/presets/nope/instantiate", json={}).status_code == 404
    bad_runtime = client.post("/api/presets/worker/instantiate", json={"runtime": "nope"})
    assert bad_runtime.status_code == 400


def test_orchestrator_created_in_empty_network(dashboard_home, monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_AUTO_ORCHESTRATOR", "1")
    monkeypatch.setenv("AGENT_DASHBOARD_DEFAULT_RUNTIME", "fake")
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        nodes = client.get("/api/network").json()["nodes"]
        assert [(n["preset"], n["position"]) for n in nodes] == [("orchestrator", {"x": 0, "y": 0})]
        assert nodes[0]["options"]["manager"]
        assert client.post("/api/presets/bootstrap").json() == {"created": None}
    # A second start with a non-empty network adds nothing.
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        assert len(client.get("/api/network").json()["nodes"]) == 1
        client.delete(f"/api/nodes/{nodes[0]['id']}")
        created = client.post("/api/presets/bootstrap").json()["created"]
        assert created["preset"] == "orchestrator"


def test_preset_values_are_copied_and_older_agents_settle_once(services):
    presets = services.get("presets")
    made = presets.instantiate("repo-controller")
    assert made.skills == ["repo-workflow", "repo-control"] and made.options.rank == "mid"
    assert presets.settle() == []

    # Stored before presets became starting values.
    def age(state):
        agent = state.nodes[made.id]
        agent.preset_applied, agent.skills, agent.options.rank = False, ["extra"], None

    services.graph.mutate(age)
    assert presets.settle() == [made.id]
    agent = services.graph.get_agent(made.id)
    assert agent.skills == ["extra", "repo-workflow", "repo-control"]
    assert agent.options.rank == "mid"
    # From now on they are the agent's own, so they can go.
    services.graph.update_agent(made.id, skills=[])
    assert presets.settle() == [] and services.graph.get_agent(made.id).skills == []
    names = [e.name for e in services.get("skills").effective(made.id)]
    assert "repo-control" not in names


@pytest.mark.parametrize("preset", sorted(BUILTIN))
def test_preset_instructions_keep_the_hard_rules(preset):
    text = (BUILTIN_PRESETS / preset / "instructions.md").read_text().lower()
    assert "anet" in text
    assert "secret" in text
    assert "blocker" in text


def test_presets_list_what_their_role_brings(client):
    """PLAN.md 11.6: a manager's role capabilities and the role skills come with the preset."""
    presets = {p["id"]: p for p in client.get("/api/presets").json()}
    manager = presets["manager"]
    assert manager["role_capabilities"] == sorted(MANAGER_CAPABILITIES)
    assert manager["role_skills"] == sorted(ROLE_SKILLS["manager"][0])
    assert presets["orchestrator"]["role_capabilities"] == sorted(MANAGER_CAPABILITIES)
    coordinator = presets["coordinator"]
    assert coordinator["role_capabilities"] == ["messages.scope"]
    assert coordinator["role_skills"] == sorted(ROLE_SKILLS["coordinator"][0])
    assert presets["worker"]["role_capabilities"] == presets["worker"]["role_skills"] == []
