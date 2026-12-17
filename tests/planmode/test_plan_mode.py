"""Plan mode as an agent option: from the preset, per agent, switched live; no defaults above."""

from agent_dashboard.testing import create_agent


def test_a_preset_with_plan_mode_starts_its_agents_in_it(client):
    body = {"name": "Planner", "runtime": "fake", "plan_mode": True}
    made = client.post("/api/presets", json=body)
    assert made.status_code == 201, made.text
    assert made.json()["plan_mode"] is True
    agent = client.post(f"/api/presets/{made.json()['id']}/instantiate", json={}).json()
    assert agent["options"]["plan_mode"] is True

    plain = client.post("/api/presets/worker/instantiate", json={}).json()
    assert plain["options"]["plan_mode"] is False


def test_plan_mode_is_per_agent_and_switched_live(client, app):
    agent = create_agent(client, "a")
    assert agent["options"]["plan_mode"] is False
    url = f"/api/agents/{agent['id']}"
    stopped = client.post(f"{url}/plan/apply").json()
    assert not stopped["applied"] and "next start" in stopped["detail"]

    options = {**agent["options"], "plan_mode": True}
    assert client.patch(f"/api/nodes/{agent['id']}", json={"options": options}).is_success
    assert client.post(f"{url}/start").status_code == 200
    session = app.state.services.runtimes.get("fake").sessions[agent["id"]]
    assert session.plan is True

    options["plan_mode"] = False
    client.patch(f"/api/nodes/{agent['id']}", json={"options": options})
    assert client.post(f"{url}/plan/apply").json()["applied"]
    assert session.plan_changes == [False]


def test_project_and_dashboard_settings_have_no_plan_mode(client):
    project = client.get("/api/projects").json()[0]
    assert "plan_mode" not in project["settings"]
    assert "plan_mode" not in project["effective_settings"]
