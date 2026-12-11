"""Setting the compute bridge up for a dashboard-provisioned project (PLAN.md 7.2, WP-E2):
fake terok behind the CLI seam, a fake computeMCP gateway and a prebuilt client kit."""

from __future__ import annotations

from agent_dashboard.bridge import mounts
from agent_dashboard.bridge.gateway import gateway_port
from agent_dashboard.domain.projects import RuntimeBinding
from agent_dashboard.runtime.terok.runtime import TerokRuntime
from agent_dashboard.testing import FakeComputeGateway, add_agent, shared_root


def _prebuilt_kit(services) -> None:
    kit = mounts.kit_dir(services.config.state_dir)
    (kit / "bin").mkdir(parents=True)
    (kit / "bin" / "computemcp-mcp").write_text("#!/bin/sh\n")
    (kit / "wheelhouse").mkdir()
    (kit / "wheelhouse" / "STAMP").write_text("x\n")


def test_bridge_switch_adds_and_removes_exactly_its_mount_and_grant(
    app, client, fake_terok, tmp_path
):
    services = app.state.services
    _prebuilt_kit(services)
    runtime = TerokRuntime(services.config, fake_terok)  # type: ignore[arg-type]
    runtime.binding_of = services.projects.binding
    services.runtimes.register(runtime)
    bridge = services.get("bridge")
    bridge.gateway = FakeComputeGateway(tmp_path / "gateway")
    bridge._info = None

    async def no_kit(container):
        return False

    bridge.container_has_kit = no_kit  # type: ignore[method-assign]
    offers = bridge.offers()
    offers.set("hal", "dashboard", True)
    bridge.registry.save(offers)
    project_id = services.projects.default_id()
    name = runtime.provisioned_name(project_id)
    original = [
        "--volume",
        f"{shared_root(services)}:/agentdash:ro,z",
        "--network",
        "slirp4netns",
        "--volume",
        "/data/x:/agentdash/links/x:ro,z",
    ]
    legacy = ["--volume", "/old/bridge:/opt/terok-slurm-bridge/bridge:ro,z"]
    fake_terok.projects[name] = {
        **fake_terok.projects["new"],
        "name": name,
        "tasks_root": str(fake_terok.root / "tasks" / name),
        "podman_args": original + legacy,
        "shield_allow": ["example.org"],
    }
    services.projects.set_binding(
        project_id, RuntimeBinding(target=name, mode="provisioned", status="ready")
    )
    agent = add_agent(services, "Worker", runtime="terok")
    other = add_agent(services, "Other", runtime="terok")
    for node in (agent, other):
        assert client.post(f"/api/agents/{node.id}/start").status_code == 200
    assert client.post(f"/api/agents/{other.id}/stop").status_code == 200

    # The panel offers the button instead of the hint.
    status = client.get(f"/api/agents/{agent.id}/bridge").json()
    assert status["status"] == "not_provisioned" and status["can_set_up"] and not status["hint"]

    r = client.post(f"/api/projects/{project_id}/bridge", json={"enabled": True, "agent": agent.id})
    assert r.status_code == 200, r.text
    project = fake_terok.projects[name]
    kit = mounts.kit_dir(services.config.state_dir)
    # The replaced terok-slurm-bridge mounts go, every other option stays.
    assert project["podman_args"] == original + ["--volume", f"{kit}:{mounts.KIT_TARGET}:ro,z"]
    grant = mounts.shield_grant(gateway_port())
    assert project["shield_allow"] == ["example.org", grant]
    result = r.json()
    assert result["recreated"] == ["Worker"] and result["marked"] == ["Other"]
    assert any(c[0] == "recreate" for c in fake_terok.calls)  # the panel's agent, now
    assert runtime._load_state(other)["recreate"] is True  # the other one, at its next start
    assert services.projects.get(project_id).runtime_binding.bridge is True

    r = client.post(f"/api/projects/{project_id}/bridge", json={"enabled": False})
    assert r.status_code == 200, r.text
    assert fake_terok.projects[name]["podman_args"] == original
    assert fake_terok.projects[name]["shield_allow"] == ["example.org"]
    assert services.projects.get(project_id).runtime_binding.bridge is False

    services.projects.set_binding(
        project_id, RuntimeBinding(target="new", mode="adopted", status="ready")
    )
    r = client.post(f"/api/projects/{project_id}/bridge", json={"enabled": True})
    assert r.status_code == 409 and "not created by the dashboard" in r.text
    assert fake_terok.projects["new"]["podman_args"] == []


def test_enabling_without_a_kit_or_checkout_is_refused(app, client, fake_terok, monkeypatch):
    services = app.state.services
    monkeypatch.setenv("AGENT_DASHBOARD_COMPUTEMCP_SRC", str(services.config.state_dir / "none"))
    runtime = TerokRuntime(services.config, fake_terok)  # type: ignore[arg-type]
    runtime.binding_of = services.projects.binding
    services.runtimes.register(runtime)
    project_id = services.projects.default_id()
    name = runtime.provisioned_name(project_id)
    fake_terok.projects[name] = {**fake_terok.projects["new"], "name": name, "podman_args": []}
    services.projects.set_binding(
        project_id, RuntimeBinding(target=name, mode="provisioned", status="ready")
    )
    r = client.post(f"/api/projects/{project_id}/bridge", json={"enabled": True})
    assert r.status_code == 409 and "AGENT_DASHBOARD_COMPUTEMCP_SRC" in r.text
    assert fake_terok.projects[name]["podman_args"] == []
