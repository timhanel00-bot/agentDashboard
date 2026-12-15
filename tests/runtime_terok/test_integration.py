"""TerokRuntime inside the app: registration, and the SessionService driving it end to end
(fake terok behind the CLI seam, scripted ACP agent process)."""

from __future__ import annotations

from agent_dashboard.domain.projects import RuntimeBinding
from agent_dashboard.runtime.terok.runtime import TerokRuntime
from agent_dashboard.testing import add_agent, agent_text, run_turn, shared_root, wait_until


def test_terok_absent_is_reported_in_health(client):
    runtimes = {r["name"]: r for r in client.get("/api/runtimes").json()}
    assert "terok" not in runtimes and runtimes["fake"]["default"] is True
    failed = client.get("/api/health").json()["failed"]
    assert "not installed" in failed["runtime.terok"]


def test_unavailable_terok_is_never_the_default(app, fake_terok):
    services = app.state.services
    runtime = TerokRuntime(services.config, fake_terok, unavailable="project list failed")
    services.runtimes.register(runtime)
    assert services.runtimes.default == "fake"


def install(app, fake_terok, adopt: str | None = "agent-dashboard-test") -> TerokRuntime:
    """Register the terok runtime as the terok feature does; with ``adopt`` the first project
    runs in that (fake) terok project, which already has the shared mount."""
    services = app.state.services
    runtime = TerokRuntime(services.config, fake_terok)  # type: ignore[arg-type]
    runtime.binding_of = services.projects.binding
    services.runtimes.register(runtime)
    if adopt:
        fake_terok.mount_shared(adopt, shared_root(services))
        services.projects.set_binding(
            services.projects.default_id(),
            RuntimeBinding(target=adopt, mode="adopted", status="ready"),
        )
    return runtime


def test_session_service_end_to_end(app, client, fake_terok):
    runtime = install(app, fake_terok)
    services = app.state.services
    agent = add_agent(
        services,
        "Worker",
        runtime="terok",
        runtime_options={"project": "agent-dashboard-test"},
        role_instructions="You are a test worker.",
    )
    assert client.get("/api/runtimes").json()[0]["name"]  # still serves
    response = client.post(f"/api/agents/{agent.id}/start")
    assert response.status_code == 200, response.text
    stored = services.graph.get_agent(agent.id)
    assert stored.runtime_ref and stored.session_id
    info = runtime.task_info(stored)
    assert info and info["project"] == "agent-dashboard-test"

    instructions = runtime.mailbox_dir(stored).parent / "instructions.md"
    assert "You are a test worker." in instructions.read_text()

    rows = run_turn(client, agent.id, "think hmm\nhello")
    assert agent_text(rows) == "echo: hello"
    assert [r["kind"] for r in rows][:2] == ["user_message", "agent_thought"]
    assert rows[-1]["data"]["stop_reason"] == "end_turn"
    _, wrapper, env = fake_terok.acp_calls[-1]
    assert wrapper == "terok-claude-acp" and env["AGENT_NET_DIR"] == "/home/dev/.terok/network"
    assert "CLAUDE_CONFIG_DIR" not in env  # no token: terok's shared Claude folder

    # stop, start again: the same ACP session is resumed and remembers
    session_id = stored.session_id
    assert client.post(f"/api/agents/{agent.id}/stop").status_code == 200
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    assert services.graph.get_agent(agent.id).session_id == session_id
    rows = run_turn(client, agent.id, "history")
    assert "hello" in agent_text(rows)

    status = client.get(f"/api/agents/{agent.id}/status").json()
    assert status is not None
    client.delete(f"/api/nodes/{agent.id}")
    wait_until(lambda: not fake_terok.tasks)


def test_start_failure_marks_error(app, client, fake_terok):
    install(app, fake_terok)
    services = app.state.services
    fake_terok.fail["start"] = "Vault DB unavailable. Check logs for details."
    agent = add_agent(
        services, "W", runtime="terok", runtime_options={"project": "agent-dashboard-test"}
    )
    response = client.post(f"/api/agents/{agent.id}/start")
    assert response.status_code == 409
    assert "Vault DB unavailable" in response.text
    assert "terok vault unlock" in response.text
    stored = services.graph.get_agent(agent.id)
    assert stored.state == "error" and "terok vault unlock" in (stored.error or "")
    # The user sees why: an attention item names the reason.
    items = client.get("/api/attention").json()
    assert any(i["agent"] == agent.id and "vault" in i["summary"] for i in items)


def test_first_start_provisions_the_projects_terok_project(app, client, fake_terok):
    """PLAN.md 11.3: no setting before the first start. The project gets its own terok
    project (named from its id) with the shared mount already in place, so no confirmation
    and no recreate; the image of an identical project is reused instead of built."""
    install(app, fake_terok, adopt=None)
    services = app.state.services
    project = services.projects.default_id()
    agent = add_agent(services, "Orchestrator", runtime="terok")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        response = client.post(f"/api/agents/{agent.id}/start")
        assert response.status_code == 200, response.text
        seen = []
        while not any("creating terok project" in t for t in seen):
            event = ws.receive_json()
            if event["type"] == "runtime.progress" and event["data"]["agent"] == agent.id:
                seen.append(event["data"]["text"])
    name = f"agentdash-{project}"
    assert name in fake_terok.projects and fake_terok.builds == []
    shared = shared_root(services)
    assert fake_terok.projects[name]["podman_args"] == ["--volume", f"{shared}:/agentdash:ro,z"]
    binding = services.projects.get(project).runtime_binding
    assert (binding.target, binding.mode, binding.status) == (name, "provisioned", "ready")
    assert services.graph.get_agent(agent.id).runtime_ref.startswith(f"{name}/")
    assert not any(c[0] == "set-podman-args" for c in fake_terok.calls)
    # A second agent reuses the binding: no second provisioning.
    other = add_agent(services, "Worker", runtime="terok")
    assert client.post(f"/api/agents/{other.id}/start").status_code == 200
    assert sum(c[0] == "provision" for c in fake_terok.calls) == 1


def test_provisioning_builds_an_image_only_when_none_can_be_reused(app, client, fake_terok):
    install(app, fake_terok, adopt=None)
    fake_terok.images.clear()
    services = app.state.services
    agent = add_agent(services, "O", runtime="terok")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    first = f"agentdash-{services.projects.default_id()}"
    assert fake_terok.builds == [first]
    # The next project reuses the image the first one built.
    second = client.post("/api/projects", json={"name": "two"}).json()
    other = add_agent(services, "W", runtime="terok", project=second["id"])
    assert client.post(f"/api/agents/{other.id}/start").status_code == 200
    assert fake_terok.builds == [first]
    assert f"agentdash-{second['id']}" in fake_terok.images


def test_provisioning_failure_says_what_failed(app, client, fake_terok):
    install(app, fake_terok, adopt=None)
    fake_terok.fail["provision"] = "git gate sync failed: no such file"
    services = app.state.services
    agent = add_agent(services, "O", runtime="terok")
    response = client.post(f"/api/agents/{agent.id}/start")
    assert response.status_code == 409
    assert "setting up terok project agentdash-" in response.text
    assert "git gate sync failed" in response.text and "next start" in response.text
    binding = services.projects.get(services.projects.default_id()).runtime_binding
    assert binding.status == "failed" and "git gate" in binding.detail
    assert services.graph.get_agent(agent.id).state == "error"
    # Fixed: the next start provisions and starts.
    del fake_terok.fail["provision"]
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200


def test_deleting_a_project_deletes_only_a_provisioned_terok_project(app, client, fake_terok):
    install(app, fake_terok, adopt=None)
    services = app.state.services
    second = client.post("/api/projects", json={"name": "two"}).json()
    agent = add_agent(services, "W", runtime="terok", project=second["id"])
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    name = f"agentdash-{second['id']}"
    preview = client.get(f"/api/projects/{second['id']}/delete-preview").json()
    assert preview["agents"] == 2 and name in preview["runtime_cleanup"]
    assert client.delete(f"/api/projects/{second['id']}").status_code == 200
    assert name not in fake_terok.projects and not fake_terok.tasks
    # An adopted terok project is never deleted.
    third = client.post("/api/projects", json={"name": "three"}).json()
    services.projects.set_binding(
        third["id"], RuntimeBinding(target="agent-dashboard-test", mode="adopted", status="ready")
    )
    assert client.get(f"/api/projects/{third['id']}/delete-preview").json()["runtime_cleanup"] == ""
    assert client.delete(f"/api/projects/{third['id']}").status_code == 200
    assert "agent-dashboard-test" in fake_terok.projects


def test_adopting_a_terok_project_asks_first(app, client, fake_terok):
    install(app, fake_terok, adopt=None)
    services = app.state.services
    project = services.projects.default_id()
    targets = client.get(f"/api/projects/{project}/binding-targets").json()
    assert {"name": "agent-dashboard-test", "owned": True} in targets
    url = f"/api/projects/{project}/binding"
    preview = client.post(url, json={"target": "agent-dashboard-test"}).json()
    assert preview["needs_confirmation"] and "/agentdash" in preview["text"]
    assert fake_terok.projects["agent-dashboard-test"]["podman_args"] == []
    done = client.post(url, json={"target": "agent-dashboard-test", "confirm": True}).json()
    assert done["project"]["runtime_binding"]["mode"] == "adopted"
    shared = shared_root(services)
    assert fake_terok.projects["agent-dashboard-test"]["podman_args"] == [
        "--volume",
        f"{shared}:/agentdash:ro,z",
    ]
    agent = add_agent(services, "W", runtime="terok")
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    assert not any(c[0] == "provision" for c in fake_terok.calls)
    # With a task in it, the binding cannot change any more.
    response = client.post(url, json={"target": None})
    assert response.status_code == 400 and "tasks" in response.text


def test_shared_mount_needs_the_users_confirmation(app, client, fake_terok):
    """PLAN.md 7.1: a project without the shared folder mount is changed only after the user
    confirmed it, and a project the dashboard did not create needs a second confirmation."""
    install(app, fake_terok, adopt=None)
    services = app.state.services
    # The project adopted "new" without the mount (as data from before projects may have).
    services.projects.set_binding(
        services.projects.default_id(), RuntimeBinding(target="new", mode="adopted", status="ready")
    )
    agent = add_agent(services, "W", runtime="terok")
    steps = client.get(f"/api/agents/{agent.id}/runtime-setup").json()
    assert [s["id"] for s in steps] == ["terok-shared-mount:new"]
    assert steps[0]["second_confirmation"] == "terok-foreign-project:new"
    response = client.post(f"/api/agents/{agent.id}/start")
    assert response.status_code == 409 and "confirmation" in response.text
    assert fake_terok.projects["new"]["podman_args"] == []
    # One confirmation is not enough for a foreign project.
    remaining = client.post(
        f"/api/agents/{agent.id}/runtime-setup", json={"confirm": ["terok-shared-mount:new"]}
    ).json()
    assert len(remaining) == 1 and fake_terok.projects["new"]["podman_args"] == []
    remaining = client.post(
        f"/api/agents/{agent.id}/runtime-setup",
        json={"confirm": ["terok-shared-mount:new", "terok-foreign-project:new"]},
    ).json()
    assert remaining == []
    shared = shared_root(services)
    assert fake_terok.projects["new"]["podman_args"] == ["--volume", f"{shared}:/agentdash:ro,z"]
    assert client.get(f"/api/agents/{agent.id}/runtime-setup").json() == []
    # The fake runtime needs no setup.
    plain = add_agent(services, "P")
    assert client.get(f"/api/agents/{plain.id}/runtime-setup").json() == []


def test_with_a_claude_token_each_agent_gets_its_own_claude_folder(app, client, fake_terok):
    runtime = install(app, fake_terok)
    services = app.state.services
    token = "sk-ant-oat01-" + "x" * 40
    assert client.put("/api/settings/claude-login", json={"token": token}).json()["set"]
    assert (runtime.claude_login.path.stat().st_mode & 0o777) == 0o600
    assert client.put("/api/settings/claude-login", json={"token": "nope"}).status_code == 400
    agent = add_agent(
        services, "Worker", runtime="terok", runtime_options={"project": "agent-dashboard-test"}
    )
    assert client.post(f"/api/agents/{agent.id}/start").status_code == 200
    _, _, env = fake_terok.acp_calls[-1]
    assert env["CLAUDE_CONFIG_DIR"] == "/home/dev/.terok/claude"
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] is None  # by name: podman reads it from its env
    assert services.sessions.session(agent.id).env == {"CLAUDE_CODE_OAUTH_TOKEN": token}
    assert not client.delete("/api/settings/claude-login").json()["set"]
    client.delete(f"/api/nodes/{agent.id}")
    wait_until(lambda: not fake_terok.tasks)
