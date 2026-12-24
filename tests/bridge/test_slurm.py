"""A machine's Slurm settings, written into its own file with the verified edit."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from agent_dashboard.bridge import slurm
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles, parse_targets
from agent_dashboard.bridge.host_setup import HostSetup, SetupError
from agent_dashboard.bridge.models import Partitions, SlurmSettings
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.store import new_id

# As the dashboard's add-machine writes it (computeMCP's wizard: commented defaults included).
MACHINE = """[targets.rosi]
ssh_targets = ["rosi"]
client_key = "~/.config/computeMCP-gateway/container_key"
interactive_auth = true

[targets.rosi.bundle]
source = "computemcp-container"
# auto-deploy = true
# provision-env = []

[targets.rosi.container]
runtime = "apptainer"
storage-root = "/scratch/me/computemcp"
image = "docker://ubuntu:24.04"

[targets.rosi.environments.cuda]
image = "docker://nvidia/cuda:13.0.0-devel-ubuntu24.04"
idle_stop = 600
"""
CONFIG = 'config-version = 2\ninclude = ["systems/rosi.toml"]\n\n[server]\nport = 2222\n'

SITE = {
    "jobs": True,
    "sbatch": {
        "options": [
            {"key": "ntasks-per-node", "value": 1},
            {"key": "constraint", "value": "a100"},
        ],
        "mapping": {"gpus-per-node": "gres", "cpus-per-node": "cpus-per-task"},
    },
    "srun": {"options": [{"key": "cpu-bind", "value": "none"}], "mapping": {"nodes": "nodes"}},
    "bundle": {
        "deploy_dir": "/scratch/me/computemcp/bundle",
        "provision_env": ["export PATH=/opt/apptainer/bin:$PATH"],
    },
}


@pytest.fixture
def machine(tmp_path):
    files = GatewayFiles(tmp_path / "gw")
    (files.directory / "systems").mkdir(parents=True)
    files.config.write_text(CONFIG)
    path = files.directory / "systems" / "rosi.toml"
    path.write_text(MACHINE)
    path.chmod(0o640)
    return HostSetup(tmp_path / "state"), files, path


def test_slurm_goes_on_without_a_job_kind_and_off_again(machine):
    setup, files, path = machine
    settings = SlurmSettings.model_validate(SITE)
    old = setup.set_slurm(files, "rosi", settings)
    assert old == MACHINE
    text = path.read_text()
    assert path.stat().st_mode & 0o777 == 0o640
    # New tables sit before the environments; the comments of [bundle] stay.
    assert text.index("[targets.rosi.slurm.sbatch]") < text.index("[targets.rosi.environments")
    assert "# auto-deploy = true" in text
    parsed = tomllib.loads(text)
    raw = parsed["targets"]["rosi"]
    assert raw["slurm"]["sbatch"] == {
        "ntasks-per-node": 1,
        "constraint": "a100",
        "mapping": {"gpus-per-node": "gres", "cpus-per-node": "cpus-per-task"},
    }
    assert raw["bundle"]["source"] == "computemcp-container"
    # Nothing can run by accident: the only queue is a partition name.
    assert raw["queues"] == {slurm.STUB: {"partition": "none"}}
    assert raw["slurm"]["resource-pool"] == "rosi" and "rosi" in parsed["resource_pools"]
    # A container that lives as long as its job has no idle stop.
    assert raw["environments"]["cuda"] == {"image": "docker://nvidia/cuda:13.0.0-devel-ubuntu24.04"}
    # Both units are one target of the gateway.
    units = parse_targets(parsed)
    assert {u: (c.multijob, c.gateway_target, c.environment) for u, c in units.items()} == {
        "rosi": (True, "rosi", "default"),
        "rosi.cuda": (True, "rosi", "cuda"),
    }
    assert units["rosi"].home == "/scratch/me/computemcp-homes/rosi"
    want = settings.model_copy(update={"job_limit": 2, "storage": "/scratch/me/computemcp"})
    assert slurm.read(raw, 2) == want
    # Saving the same again changes nothing.
    setup.set_slurm(files, "rosi", settings)
    assert path.read_text() == text

    setup.set_slurm(files, "rosi", settings.model_copy(update={"jobs": False}))
    parsed = tomllib.loads(path.read_text())
    assert not {"slurm", "queues", "node", "allocation"} & set(parsed["targets"]["rosi"])
    assert "resource_pools" not in parsed and "[targets.rosi.slurm" not in path.read_text()
    assert parse_targets(parsed)["rosi.cuda"].gateway_target == "rosi.cuda"


def test_what_the_gateway_would_refuse_is_refused(machine):
    setup, files, path = machine
    clash = {**SITE, "sbatch": {**SITE["sbatch"], "options": [{"key": "gres", "value": "gpu:1"}]}}
    with pytest.raises(ValidationError, match="'gres' conflicts"):
        SlurmSettings.model_validate(clash)
    tasks = {**SITE, "sbatch": {"options": [], "mapping": {"cpus-per-node": "cpus-per-task"}}}
    with pytest.raises(ValidationError, match="ntasks-per-node = 1"):
        SlurmSettings.model_validate(tasks)
    for key, why in (("wrap", "passes on"), ("partition", "job kinds"), ("time", "job kinds")):
        with pytest.raises(ValidationError, match=why):
            SlurmSettings.model_validate({"srun": {"options": [{"key": key, "value": "x"}]}})
    # The name the machine's own container has in its jobs.
    path.write_text(MACHINE.replace("environments.cuda", "environments.default"))
    with pytest.raises(SetupError, match="'default'"):
        setup.set_slurm(files, "rosi", SlurmSettings.model_validate(SITE))
    # A table written inline is not edited: the file stays as it is.
    inline = MACHINE.replace(
        "interactive_auth = true", "interactive_auth = true\nslurm = { resource-pool = 'x' }"
    )
    path.write_text(inline)
    with pytest.raises(SetupError, match="could not be edited safely"):
        setup.set_slurm(files, "rosi", SlurmSettings.model_validate(SITE))
    assert path.read_text() == inline


def test_written_settings_load_in_computemcp(machine, tmp_path):
    """Run where computeMCP is installed (the gateway's venv); skipped otherwise."""
    cm_config = pytest.importorskip("compute_mcp.config")
    setup, files, path = machine
    key = tmp_path / "container_key"
    key.write_text("unused")
    (tmp_path / "container_key.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI test\n")
    path.write_text(MACHINE.replace("~/.config/computeMCP-gateway/container_key", str(key)))
    files.config.write_text(
        CONFIG + '\n[clients.admin]\ntoken_hash = "sha256:' + "0" * 64 + '"\nadmin = true\n'
        "access = {}\n"
    )
    for site in (SITE, {"jobs": True}):
        setup.set_slurm(files, "rosi", SlurmSettings.model_validate(site))
        assert set(cm_config.load_config(files.config).targets) == {"rosi"}
        setup.set_slurm(files, "rosi", SlurmSettings.model_validate({**site, "jobs": False}))
        assert set(cm_config.load_config(files.config).targets) == {"rosi", "rosi.cuda"}


def test_settings_and_limits_through_the_api(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, gateway, bridge = make_env(client, tmp_path)
    bridge.host.own_gateway = lambda: False  # type: ignore[method-assign]
    node = AgentNode(id=new_id(), name="bench", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(node))
    offers = bridge.offers()
    offers.set("hal", "dashboard", True)
    bridge.registry.save(offers)

    got = client.get("/api/bridges/hal/slurm").json()
    assert got["editable"] and got["settings"]["jobs"] is False
    # A client that exists before the switch gets the new limit as well.
    assert client.post(f"/api/agents/{node.id}/bridge/hal/open").status_code == 200
    (cid,) = gateway.enrolled()
    body = {**SITE, "job_limit": 3, "bundle": {"deploy_dir": "", "provision_env": []}}
    path = gateway.files.directory / "systems" / "hal.toml"
    before = path.read_text()

    # The storage folder needs its full path, which only the machine knows.
    home = Partitions(problem="no login")

    async def read(files, cfg):
        return home

    bridge.read_cluster = read
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.status_code == 409 and r.json()["detail"]["field"] == "storage"
    assert path.read_text() == before and not any(c[0] == "stop" for c in gateway.calls)
    home = Partitions(home="/home/me")

    # Open now: the gateway keeps a connected route across a reload, so it goes first, with the
    # old settings still in force, and the user is asked.
    r = client.put("/api/bridges/hal/slurm", json=body)
    assert r.status_code == 409 and r.json()["detail"]["needs_confirm"]
    message = r.json()["detail"]["message"]
    assert "bench" in message and "new home folders" in message and path.read_text() == before
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.status_code == 200, r.text
    last = [c[0] for c in gateway.calls if c[0] in ("stop", "reload")]
    assert last[last.index("stop") :][:2] == ["stop", "reload"]
    assert r.json()["settings"]["storage"] == "/home/me/computemcp"
    assert next(c for c in r.json()["checks"] if c["id"] == "kinds")["state"] == "missing"
    clients = tomllib.loads(gateway.files.config.read_text())["clients"]
    assert clients[cid]["access"] == {"hal": {"max-jobs": 3}}
    unit = next(u for u in client.get("/api/bridges").json() if u["id"] == "hal")
    assert unit["jobs"] is True
    # Without a job kind nothing starts.
    r = client.post("/api/bridges/hal/shared", json={})
    assert r.status_code == 409 and "does not run in" in r.text
    # What belongs to a container that stays up is refused.
    r = client.post(
        "/api/bridges/hal/environments", json={"name": "u", "image": "x", "idle_stop": 60}
    )
    assert r.status_code == 409 and "as long as their job" in r.text
    r = client.post("/api/bridges/hal/environments", json={"name": "default", "image": "x"})
    assert r.status_code == 409 and "own container" in r.text

    # The gateway refuses: both files are put back.
    texts = path.read_text(), gateway.files.config.read_text()
    real = gateway.reload

    async def refuse():
        raise GatewayError(400, "no")

    gateway.reload = refuse
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json={**body, "jobs": False})
    assert r.status_code == 409 and "nothing was changed" in r.text
    assert (path.read_text(), gateway.files.config.read_text()) == texts
    gateway.reload = real
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json={**body, "jobs": False})
    assert r.status_code == 200, r.text
    clients = tomllib.loads(gateway.files.config.read_text())["clients"]
    assert all(c["access"] == {"hal": {}} for k, c in clients.items() if k == cid)
