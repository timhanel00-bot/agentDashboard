"""Models and effort (PLAN.md 11.11): they reach the runtime, and the catalogue merges."""

from agent_dashboard.runtime.base import ModelOption, ModelReport
from agent_dashboard.testing import create_agent


def test_model_and_effort_reach_the_runtime_and_the_catalogue_merges(client, app, dashboard_home):
    services = app.state.services
    agent = create_agent(client, "a", agent_cli="claude", model="opus", effort="high")
    assert client.post(f"/api/agents/{agent['id']}/start").status_code == 200
    session = services.runtimes.get("fake").sessions[agent["id"]]
    assert (session.model, session.effort) == ("opus", "high")

    # A change on the running agent is applied live.
    client.patch(f"/api/nodes/{agent['id']}", json={"model": "sonnet", "effort": None})
    result = client.post(f"/api/agents/{agent['id']}/model/apply").json()
    assert result["applied"] and session.model_changes == [("sonnet", None)]

    # Built-in, then the user's models.yml, then what a session reported.
    (dashboard_home / "config" / "models.yml").write_text(
        "vendors:\n  claude:\n    models:\n"
        "      - {id: opus, label: My Opus, efforts: [low]}\n"
        "      - {id: claude-x-1, label: X}\n"
    )
    services.get("models").catalogue.learn(
        "claude",
        ModelReport(
            models=[ModelOption(id="claude-y-2", label="Y")],
            current_model="claude-y-2",
            efforts=[ModelOption(id="max", label="Max")],
        ),
        "claude-y-2",
    )
    vendors = {v["id"]: v for v in client.get("/api/models").json()["vendors"]}
    claude = {m["id"]: m for m in vendors["claude"]["models"]}
    assert vendors["claude"]["name"] == "Claude Code" and "codex" in vendors
    assert claude["opus"]["label"] == "My Opus"
    assert [e["id"] for e in claude["opus"]["efforts"]] == ["low"]
    assert claude["sonnet"]["source"] == "builtin" and claude["claude-x-1"]["efforts"] == []
    assert [e["id"] for e in claude["claude-y-2"]["efforts"]] == ["max"]
    assert claude["claude-y-2"]["source"] == "session"


def test_provider_switch_opens_a_new_session_and_blocks_chat_until_applied(client, app):
    agent = create_agent(client, "Reviewer", agent_cli="claude")
    node = f"/api/nodes/{agent['id']}"
    lifecycle = f"/api/agents/{agent['id']}"
    started = client.post(f"{lifecycle}/start").json()
    runtime = app.state.services.runtimes.get("fake")
    old_session = runtime.sessions[agent["id"]]

    updated = client.patch(node, json={"agent_cli": "opencode"}).json()
    assert updated["session_cli"] == "claude"
    assert client.post(f"{lifecycle}/prompt", json={"text": "hi"}).status_code == 409
    assert client.post(f"{lifecycle}/model/apply").json()["applied"]
    switched = client.get(node).json()
    assert switched["session_cli"] == "opencode"
    assert switched["session_id"] != started["session_id"]
    assert runtime.sessions[agent["id"]] is not old_session
    assert client.post(f"{lifecycle}/prompt", json={"text": "hi"}).status_code == 202


def test_add_provider_makes_it_available_to_model_picker(client):
    provider = {"id": "custom-acp", "name": "Custom ACP"}
    assert client.post("/api/providers", json=provider).status_code == 201
    assert client.post("/api/providers", json=provider).status_code == 409
    assert provider in client.get("/api/providers").json()
    assert any(v["id"] == provider["id"] for v in client.get("/api/models").json()["vendors"])


def test_codex_models_come_from_its_sessions_alone(client, app):
    """No list is shipped: an old one offered models the account cannot use."""
    models = lambda: next(  # noqa: E731
        v for v in client.get("/api/models").json()["vendors"] if v["id"] == "codex"
    )
    assert (models()["name"], models()["models"]) == ("Codex", [])
    learn = app.state.services.get("models").catalogue.learn
    high = [ModelOption(id="high", label="High")]
    for name in ("gpt-old", "gpt-new"):
        option = ModelOption(id=name, label=name)
        learn("codex", ModelReport(models=[option], current_model=name, efforts=high), None)
    assert (models()["name"], [m["id"] for m in models()["models"]]) == ("Codex", ["gpt-new"])


def test_start_announces_models_after_the_catalogue_is_saved(client, app, monkeypatch):
    from agent_dashboard.runtime.fake import FakeSession

    report = ModelReport(models=[ModelOption(id="new", label="New")])
    monkeypatch.setattr(FakeSession, "model_report", lambda self: report)
    services = app.state.services
    updates = []
    services.bus.subscribe("models.updated", lambda event: updates.append(event.data))
    agent = create_agent(client, "worker", agent_cli="codex")
    assert client.post(f"/api/agents/{agent['id']}/start").status_code == 200
    assert updates == [{"provider": "codex"}]
    vendors = {v["id"]: v for v in client.get("/api/models").json()["vendors"]}
    assert [m["id"] for m in vendors["codex"]["models"]] == ["new"]
