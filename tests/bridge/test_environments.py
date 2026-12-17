"""Environments: several containers of one machine behind its one login (computeMCP PR #30).
Each is a unit of its own (``<machine>.<env>``), written into the machine's own file."""

from __future__ import annotations

import asyncio
import tomllib

import pytest

from agent_dashboard.bridge.gateway import GatewayFiles, parse_targets
from agent_dashboard.bridge.host_setup import HostSetup, SetupError
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.base import RuntimeStatus
from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.store import new_id
from agent_dashboard.testing import FakeComputeGateway

MACHINE = """# hal, written by hand
[targets.hal]
ssh_targets = ["hal"]

[targets.hal.bundle]
source = "computemcp-container"

[targets.hal.container]
runtime = "docker"
image = "ubuntu:24.04"
gpus = ["nvidia"]
"""
CONFIG = 'include = ["systems/hal.toml"]\n\n[server]\nport = 2222\n'


def test_environments_are_targets_of_their_own():
    extra = '[targets.hal.environments.project-a]\n\n[targets.hal.environments.rocm]\nimage = "rocm/dev"\ngpus = ["amd"]\nidle_stop = 86400\n'  # noqa: E501
    targets = parse_targets(tomllib.loads(MACHINE + extra))
    assert set(targets) == {"hal", "hal.project-a", "hal.rocm"}
    hal, plain, rocm = targets["hal"], targets["hal.project-a"], targets["hal.rocm"]
    assert hal.can_have_environments and hal.environment_of is None
    assert (plain.environment_of, plain.image, plain.gpus, plain.own) == (
        "hal",
        "ubuntu:24.04",
        ("nvidia",),
        {},
    )
    assert (rocm.image, rocm.gpus, rocm.idle_stop, rocm.host) == (
        "rocm/dev",
        ("amd",),
        86400,
        "hal",
    )
    assert not rocm.can_have_environments
    # The home directory on the host: host-home of the unit itself, else under the storage root.
    paths = 'storage-root = "/srv/c/"\nhost-home = "/h"\n'
    hand = MACHINE.replace('gpus = ["nvidia"]\n', 'gpus = ["nvidia"]\n' + paths)
    targets = parse_targets(tomllib.loads(hand + extra))
    assert [(t.storage, t.home) for t in targets.values()] == [
        ("/srv/c/", "/h"),
        ("/srv/c/", "/srv/c/hal.project-a/home"),
        ("/srv/c/", "/srv/c/hal.rocm/home"),
    ]


@pytest.fixture
def machine_file(tmp_path):
    files = GatewayFiles(tmp_path / "gw")
    (files.directory / "systems").mkdir(parents=True)
    files.config.write_text(CONFIG)
    path = files.directory / "systems" / "hal.toml"
    path.write_text(MACHINE)
    path.chmod(0o640)
    return HostSetup(tmp_path / "state"), files, path


def test_blocks_in_the_machine_file(machine_file):
    setup, files, path = machine_file
    setup.add_environment(files, "hal", "rocm", {"image": "rocm/dev", "gpus": ["amd"]})
    setup.add_environment(files, "hal", "plain", {})
    assert path.read_text().startswith(MACHINE) and path.stat().st_mode & 0o777 == 0o640
    assert set(files.targets()) == {"hal", "hal.rocm", "hal.plain"}
    with pytest.raises(SetupError, match="already has"):
        setup.add_environment(files, "hal", "rocm", {})
    # A key written by hand stays when the dashboard changes the others.
    path.write_text(path.read_text().replace('gpus = ["amd"]', 'gpus = ["amd"]\nsandbox = "x"'))
    setup.update_environment(files, "hal", "rocm", {"image": "rocm/dev:7", "idle_stop": 3600})
    rocm = tomllib.loads(path.read_text())["targets"]["hal"]["environments"]["rocm"]
    assert rocm == {"image": "rocm/dev:7", "gpus": ["amd"], "sandbox": "x", "idle_stop": 3600}
    setup.remove_environment(files, "hal", "plain")
    setup.remove_environment(files, "hal", "rocm")
    assert path.read_text() == MACHINE and files.config.read_text() == CONFIG


def test_an_edit_that_would_change_more_is_refused(machine_file):
    setup, files, path = machine_file
    setup.add_environment(files, "hal", "rocm", {"gpus": ["amd"]})
    # The line edit cannot handle an array over several lines: the check notices.
    path.write_text(path.read_text().replace('gpus = ["amd"]', 'gpus = [\n  "amd",\n]'))
    before = path.read_text()
    with pytest.raises(SetupError, match="safely"):
        setup.update_environment(files, "hal", "rocm", {"gpus": ["intel"]})
    assert path.read_text() == before
    # Only a machine with a file of its own that config.toml includes.
    files.config.write_text("[server]\n")
    with pytest.raises(SetupError, match="by hand"):
        setup.add_environment(files, "hal", "other", {})
    assert path.read_text() == before


class FakeTerok(FakeRuntime):
    name = "terok"

    def task_info(self, agent):
        return {"project": "p", "task_id": "t1", "container": "p-cli-t1"}

    async def status(self, agent):
        return RuntimeStatus(state="running")  # type: ignore[arg-type]


def make_env(client, tmp_path, environments=True):
    services = client.app.state.services
    services.runtimes.register(FakeTerok(services.config))
    gateway = FakeComputeGateway(tmp_path / "gw", own_files=True, environments=environments)
    bridge = services.get("bridge")
    bridge.gateway, bridge._info = gateway, None

    async def has_kit(container):
        return True

    bridge.container_has_kit = has_kit  # type: ignore[method-assign]
    return services, gateway, bridge


def test_create_open_and_remove_an_environment(client, tmp_path):
    services, gateway, bridge = make_env(client, tmp_path)
    offers = bridge.offers()
    offers.set("hal", "dashboard", True)
    bridge.registry.save(offers)
    body = {"name": "ROCm", "image": "rocm/dev:7", "gpus": ["amd"], "offer": "like_machine"}
    r = client.post("/api/bridges/hal/environments", json=body)
    assert r.status_code == 201, r.text
    made = r.json()
    assert (made["id"], made["parent"], made["env"], made["name"]) == (
        "hal.rocm",
        "hal",
        "rocm",
        "ROCm",
    )
    assert made["editable"] and made["server"] == "compute-hal-rocm"
    assert [o["scope"]["scope"] for o in made["offers"]] == ["dashboard"]
    assert client.post("/api/bridges/hal/environments", json={"name": "rocm"}).status_code == 409
    topology = client.get("/api/compute/topology").json()
    assert topology["gateway"]["environments"] is True
    assert {"unit": "hal.rocm", "scope": "dashboard", "offered": True} in topology["entries"]

    node = AgentNode(id=new_id(), name="t", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(node))
    r = client.post(f"/api/agents/{node.id}/bridge/hal.rocm/open")
    assert r.status_code == 200, r.text
    (cid,) = gateway.enrolled()
    assert tomllib.loads(gateway.files.config.read_text())["clients"][cid]["targets"] == [
        "hal.rocm"
    ]
    names = [s["name"] for s in asyncio.run(bridge.mcp_servers(node))]
    assert names == ["compute-hal", "compute-hal-rocm"]

    r = client.delete("/api/bridges/hal.rocm")
    assert r.status_code == 200, r.text
    assert services.graph.get_agent(node.id).bridge_targets == []
    assert ("close_sessions", cid) in gateway.calls and ("stop", "hal.rocm") in gateway.calls
    assert gateway.enrolled() == [] and "hal.rocm" not in gateway.routes
    assert "environments" not in (gateway.files.directory / "systems" / "hal.toml").read_text()


def test_an_old_gateway_gets_no_environments(client, tmp_path):
    _services, gateway, _bridge = make_env(client, tmp_path, environments=False)
    path = gateway.files.directory / "systems" / "hal.toml"
    before = path.read_text()
    r = client.post("/api/bridges/hal/environments", json={"name": "rocm"})
    assert r.status_code == 409 and "needs_update" in r.text
    assert path.read_text() == before
    assert client.get("/api/bridge/targets").json()["environments"] is False


def test_limits_and_the_rarer_settings(client, tmp_path):
    _services, gateway, _bridge = make_env(client, tmp_path)
    path = gateway.files.directory / "systems" / "hal.toml"

    def table(*names):
        at = tomllib.loads(path.read_text())["targets"]["hal"]
        for name in names:
            at = at[name]
        return at

    def unit(name):
        return next(b for b in client.get("/api/bridges").json() if b["id"] == name)

    assert unit("hal")["cpus"] is None
    body = {"name": "big", "cpus": 0, "memory": "0", "host_home": "/srv/big", "auto_connect": True}
    r = client.post("/api/bridges/hal/environments", json=body)
    assert r.status_code == 201 and (r.json()["cpus"], r.json()["memory"]) == (0, "0")
    assert table("environments", "big") == {
        "cpus": 0,
        "memory": "0",
        "host-home": "/srv/big",
        "auto_connect": True,
    }
    # A running container keeps its limits for now, and the answer says so.
    assert client.post("/api/bridges/hal.big/connect", json={}).status_code == 200
    r = client.patch("/api/bridges/hal.big/environment", json={"cpus": 16, "host_home": None})
    assert "big keeps the old limits until the next start" in r.json()["note"]
    assert table("environments", "big") == {"cpus": 16, "memory": "0", "auto_connect": True}
    # The machine's own container: the environment inherits what it does not set.
    r = client.patch("/api/bridges/hal/limits", json={"cpus": 8, "memory": "64G"})
    assert r.status_code == 200, r.text
    assert table("container")["memory"] == "64G" and table("container")["runtime"] == "docker"
    r = client.patch("/api/bridges/hal.big/environment", json={"cpus": None, "memory": None})
    assert (r.json()["unit"]["cpus"], r.json()["unit"]["own"]["cpus"]) == (8, None)
    assert r.json()["unit"]["memory"] == "64G"
    assert client.patch("/api/bridges/hal/limits", json={"memory": "10M"}).status_code == 422


def test_docker_flags(client, tmp_path):
    """Kept as a list in the file; a change waits for the next start, which creates the
    container anew; a refused flag comes back with the gateway's reason and changes nothing."""
    _services, gateway, _bridge = make_env(client, tmp_path)
    path = gateway.files.directory / "systems" / "hal.toml"

    def table(*names):
        at = tomllib.loads(path.read_text())["targets"]["hal"]
        for name in names:
            at = at[name]
        return at

    assert client.get("/api/bridge/targets").json()["docker_args"] is True
    swap = {"memory": "2G", "docker_args": ["--memory-swap=2g", " ", "--shm-size=1g "]}
    r = client.post("/api/bridges/hal/environments", json={"name": "ci", **swap})
    assert r.status_code == 201, r.text
    assert r.json()["docker_args"] == ["--memory-swap=2g", "--shm-size=1g"]
    assert r.json()["own"]["docker_args"] == ["--memory-swap=2g", "--shm-size=1g"]
    assert table("environments", "ci")["docker-args"] == ["--memory-swap=2g", "--shm-size=1g"]
    # Stopped: a new container at the next connect. Running: the old flags until a restart.
    r = client.patch("/api/bridges/hal.ci/environment", json={"docker_args": ["--init"]})
    assert "ci starts with the new docker flags at the next connect" in r.json()["note"]
    assert client.post("/api/bridges/hal.ci/connect", json={}).status_code == 200
    r = client.patch(
        "/api/bridges/hal.ci/environment", json={"docker_args": ["--init", "--shm-size=2g"]}
    )
    note = r.json()["note"]
    assert "ci keeps the old docker flags until the next start" in note
    assert "the home folder stays" in note
    # Refused: the reason reaches the user and the file is as it was.
    before = path.read_text()
    r = client.patch(
        "/api/bridges/hal/limits", json={"memory": "4G", "docker_args": ["--privileged"]}
    )
    assert r.status_code == 409
    assert "it gives the container access to the host" in r.text and "nothing was changed" in r.text
    assert path.read_text() == before
    # The machine's own container, and null or an empty list takes the key out again.
    r = client.patch("/api/bridges/hal/limits", json={"memory": "4G", "docker_args": ["--init"]})
    assert r.status_code == 200, r.text
    assert table("container")["docker-args"] == ["--init"]
    r = client.patch("/api/bridges/hal/limits", json={"docker_args": []})
    assert "docker-args" not in table("container") and table("container")["memory"] == "4G"
    r = client.patch("/api/bridges/hal.ci/environment", json={"docker_args": None})
    assert "docker-args" not in table("environments", "ci")


def test_an_old_gateway_gets_no_docker_flags(client, tmp_path):
    _services, gateway, _bridge = make_env(client, tmp_path)
    gateway.docker_args = False
    for route in gateway.routes.values():
        route.get("container_limits", {}).pop("docker_args", None)
    path = gateway.files.directory / "systems" / "hal.toml"
    before = path.read_text()
    for r in (
        client.post(
            "/api/bridges/hal/environments", json={"name": "ci", "docker_args": ["--init"]}
        ),
        client.patch("/api/bridges/hal/limits", json={"docker_args": ["--init"]}),
    ):
        assert r.status_code == 409 and "needs_update" in r.text, r.text
    assert path.read_text() == before
    assert client.get("/api/bridge/targets").json()["docker_args"] is False
    assert client.patch("/api/bridges/hal/limits", json={"cpus": 2}).status_code == 200


def test_an_old_gateway_gets_no_limits(client, tmp_path):
    """It would refuse the whole file at its next start."""
    _services, gateway, _bridge = make_env(client, tmp_path)
    gateway.limits = False
    for route in gateway.routes.values():
        del route["container_limits"]
    path = gateway.files.directory / "systems" / "hal.toml"
    before = path.read_text()
    for r in (
        client.post("/api/bridges/hal/environments", json={"name": "big", "cpus": 0}),
        client.patch("/api/bridges/hal/limits", json={"cpus": 0}),
    ):
        assert r.status_code == 409 and "needs_update" in r.text
    assert path.read_text() == before
    assert client.post("/api/bridges/hal/environments", json={"name": "plain"}).status_code == 201
