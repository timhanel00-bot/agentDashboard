"""Dashboard-wide settings, what a project overrides, and where they take effect."""

from agent_dashboard.domain.graph import AgentOptions, AutocompactOptions
from agent_dashboard.domain.settings import SettingsOverrides
from agent_dashboard.messaging.instructions import token_budget
from agent_dashboard.testing import add_agent, await_until, create_agent


def _save(client, **changes):
    body = {**client.get("/api/settings").json(), **changes}
    response = client.put("/api/settings", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _override(client, project, **settings):
    response = client.patch(f"/api/projects/{project}", json={"settings": settings})
    assert response.status_code == 200, response.text
    return response.json()


def test_defaults_come_from_the_config_file_until_saved(app, client):
    app.state.services.config.default_unrestricted = True
    assert client.get("/api/settings").json() == {
        "autocompact_tokens": 200_000,
        "unrestricted": True,
        "agent_cli": "claude",
        "model": None,
        "thinking": None,
        "guidance": "",
    }
    _save(client, unrestricted=False)
    assert client.get("/api/settings").json()["unrestricted"] is False


def test_limits_are_checked(client):
    body = client.get("/api/settings").json()
    for tokens, status in ((0, 200), (9_999, 422), (-1, 422), (10_000, 200)):
        response = client.put("/api/settings", json={**body, "autocompact_tokens": tokens})
        assert response.status_code == status, tokens


def test_a_project_inherits_until_it_overrides(client):
    project = client.get("/api/projects").json()[0]["id"]
    _save(client, autocompact_tokens=150_000)
    view = client.get(f"/api/projects/{project}").json()
    assert view["settings"]["autocompact_tokens"] is None
    assert view["effective_settings"]["autocompact_tokens"] == 150_000

    view = _override(client, project, autocompact_tokens=80_000)
    assert view["effective_settings"]["autocompact_tokens"] == 80_000
    _save(client, autocompact_tokens=120_000)  # does not reach the project any more
    view = client.get(f"/api/projects/{project}").json()
    assert view["effective_settings"]["autocompact_tokens"] == 80_000

    view = _override(client, project)  # back to the dashboard's value
    assert view["effective_settings"]["autocompact_tokens"] == 120_000


def test_a_project_can_be_created_with_overrides(client):
    _save(client, agent_cli="claude", model="sonnet", effort="high")
    plain = client.post("/api/projects", json={}).json()
    assert plain["effective_settings"]["model"] == "sonnet"
    own = client.post(
        "/api/projects", json={"name": "own", "settings": {"agent_cli": "codex"}}
    ).json()
    # Another provider does not get the model of the dashboard's one.
    assert own["effective_settings"]["agent_cli"] == "codex"
    assert own["effective_settings"]["model"] is None


def test_new_agents_start_with_the_settings(client):
    project = client.get("/api/projects").json()[0]["id"]
    _save(client, model="sonnet", effort="high", unrestricted=True)
    agent = create_agent(client)
    assert (agent["model"], agent["effort"], agent["unrestricted"]) == ("sonnet", "high", True)
    _override(client, project, unrestricted=False)
    assert create_agent(client)["unrestricted"] is False
    # What the caller chose wins, with nothing mixed in.
    assert create_agent(client, agent_cli="claude")["model"] is None

    worker = client.post("/api/presets/worker/instantiate", json={"project": project})
    if worker.status_code < 300:
        assert worker.json()["model"] == "sonnet"


async def test_the_limit_compacts_at_the_projects_value(services):
    project = services.projects.list()[0]
    options = AgentOptions(autocompact=AutocompactOptions(enabled=False))
    agent = add_agent(services, "a", options=options)
    await services.sessions.start_agent(agent.id)

    async def turn(text):
        services.sessions.enqueue(agent.id, text, "user")
        ends = sum(r.kind == "turn_end" for r in services.sessions.transcript(agent.id))
        await await_until(
            lambda: (
                services.sessions.is_idle(agent.id)
                and sum(r.kind == "turn_end" for r in services.sessions.transcript(agent.id)) > ends
            )
        )
        return any(r.kind == "compaction" for r in services.sessions.transcript(agent.id))

    assert not await turn("usage 60000")
    services.projects.update(project.id, settings=SettingsOverrides(autocompact_tokens=50_000))
    assert "50" in token_budget(services, services.graph.get_agent(agent.id))
    assert await turn("usage 60000")


async def test_every_agent_gets_the_general_then_its_projects_guidance(client, services):
    _save(client, guidance="Answer in English.")
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    home = services.projects.default_id()
    response = client.patch(f"/api/projects/{home}", json={"guidance": "  Tuner work only.  "})
    assert response.status_code == 200 and response.json()["guidance"] == "Tuner work only."
    here = await services.sessions.build_instructions(add_agent(services, "a"))
    general, project = here.index("Answer in English."), here.index("Tuner work only.")
    assert general < project
    there = await services.sessions.build_instructions(add_agent(services, "b", project=other))
    assert "Answer in English." in there and "Tuner work only." not in there
    _save(client, guidance="")
    assert "Guidance for every agent" not in await services.sessions.build_instructions(
        add_agent(services, "c", project=other)
    )
