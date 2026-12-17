"""A machine's Slurm settings, written into its own file with the verified edit."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from agent_dashboard.bridge import slurm
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles, parse_targets
from agent_dashboard.bridge.host_setup import HostSetup, SetupError
from agent_dashboard.bridge.models import SlurmSettings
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
"""
CONFIG = 'include = ["systems/rosi.toml"]\n\n[server]\nport = 2222\n'

SITE = {
    "jobs": True,
    "node": {"cpus": 24, "gpus": 4, "memory": "378000M"},
    "allocation": {"single_node": "gpu-proportional", "multi_node": "exclusive", "max_nodes": 2},
    "sbatch": {
        "account": "proj-42",
        "options": [
            {"key": "partition", "value": "gpu"},
            {"key": "time", "value": "01:00:00"},
            {"key": "ntasks-per-node", "value": 1},
            {"key": "constraint", "value": ["a100", "ib"]},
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


def test_slurm_tables_round_trip(machine):
    setup, files, path = machine
    settings = SlurmSettings.model_validate(SITE)
    old = setup.set_slurm(files, "rosi", settings)
    assert old == MACHINE
    text = path.read_text()
    assert path.stat().st_mode & 0o777 == 0o640
    # New tables sit before the environments; the comments of [bundle] stay.
    assert text.index("[targets.rosi.slurm.sbatch]") < text.index("[targets.rosi.environments")
    assert "# auto-deploy = true" in text
    raw = tomllib.loads(text)["targets"]["rosi"]
    assert raw["slurm"]["sbatch"] == {
        "account": "proj-42",
        "partition": "gpu",
        "time": "01:00:00",
        "ntasks-per-node": 1,
        "constraint": ["a100", "ib"],
        "mapping": {"gpus-per-node": "gres", "cpus-per-node": "cpus-per-task"},
    }
    assert raw["bundle"]["source"] == "computemcp-container"
    # The environment is a multi-job target of its own, like its machine.
    targets = parse_targets(tomllib.loads(text))
    assert targets["rosi"].multijob and targets["rosi.cuda"].multijob
    assert slurm.read(raw, 2) == settings.model_copy(update={"job_limit": 2})

    # Change some, back to the login host: the Slurm tables go, node and request stay.
    settings.node.memory = "384000"
    setup.set_slurm(files, "rosi", settings.model_copy(update={"jobs": False}))
    raw = tomllib.loads(path.read_text())["targets"]["rosi"]
    assert "slurm" not in raw and raw["node"]["memory"] == 384000
    assert "[targets.rosi.slurm" not in path.read_text()


def test_hand_written_tables_keep_their_spelling(machine):
    setup, files, path = machine
    hand = MACHINE.replace(
        "[targets.rosi.environments.cuda]",
        '[targets.rosi.allocation]\ndefault-gpus = 8  # inert, kept\nsingle-node = "full"\n\n'
        '[targets.rosi.slurm.sbatch]\n# the site\'s queue\npartition = "old"\n\n'
        '[targets.rosi.slurm.sbatch-map]\nnodes = "nodes"\n\n[targets.rosi.environments.cuda]',
    )
    path.write_text(hand)
    settings = slurm.read(tomllib.loads(hand)["targets"]["rosi"], 1)
    assert settings.jobs and settings.sbatch.mapping == {"nodes": "nodes"}
    settings.sbatch.options[0].value = "gpu"
    settings.sbatch.mapping["gpus-per-node"] = "gpus-per-node"
    setup.set_slurm(files, "rosi", settings)
    text = path.read_text()
    assert '# the site\'s queue\npartition = "gpu"' in text
    assert "default-gpus = 8  # inert, kept" in text
    assert "[targets.rosi.slurm.sbatch.mapping]" not in text
    assert tomllib.loads(text)["targets"]["rosi"]["slurm"]["sbatch-map"] == {
        "nodes": "nodes",
        "gpus-per-node": "gpus-per-node",
    }


def test_what_the_gateway_would_refuse_is_refused(machine):
    setup, files, path = machine
    clash = {**SITE, "sbatch": {**SITE["sbatch"], "options": [{"key": "gres", "value": "gpu:1"}]}}
    with pytest.raises(ValidationError, match="'gres' conflicts"):
        SlurmSettings.model_validate(clash)
    tasks = {**SITE, "sbatch": {"options": [], "mapping": {"cpus-per-node": "cpus-per-task"}}}
    with pytest.raises(ValidationError, match="ntasks-per-node = 1"):
        SlurmSettings.model_validate(tasks)
    with pytest.raises(ValidationError, match="cannot be a manual option"):
        SlurmSettings.model_validate({**SITE, "srun": {"options": [{"key": "Wrap", "value": "x"}]}})
    with pytest.raises(ValidationError, match="at least one sbatch setting"):
        SlurmSettings.model_validate({"jobs": True})
    # A table written inline is not edited: the file stays as it is.
    inline = MACHINE.replace(
        "interactive_auth = true", "interactive_auth = true\nnode = { cpus = 8 }"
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
        CONFIG + '\n[clients.admin]\ntoken_hash = "sha256:' + "0" * 64 + '"\ntargets = ["*"]\n'
    )
    setup.set_slurm(files, "rosi", SlurmSettings.model_validate(SITE))
    loaded = cm_config.load_config(files.config)
    assert (
        loaded.targets["rosi"].slurm is not None and loaded.targets["rosi.cuda"].slurm is not None
    )


def test_settings_jobs_and_limits_through_the_api(client, tmp_path):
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
    # The gateway's state root needs no storage shared with the cluster any more.
    assert "state_root" not in {c["id"] for c in got["checks"]}
    # A client that exists before the switch gets the new limit as well.
    assert client.post(f"/api/agents/{node.id}/bridge/hal/open").status_code == 200
    (cid,) = gateway.enrolled()

    body = {**SITE, "node": {"cpus": 24, "gpus": 4, "memory": ""}, "job_limit": 3}
    body["bundle"] = {"deploy_dir": "", "provision_env": []}
    # Open now: the gateway keeps a connected route across a reload, so it goes first, with the
    # old settings still in force, and the user is asked.
    path = gateway.files.directory / "systems" / "hal.toml"
    before = path.read_text()
    r = client.put("/api/bridges/hal/slurm", json=body)
    assert r.status_code == 409 and r.json()["detail"]["needs_confirm"]
    assert "bench" in r.json()["detail"]["message"] and path.read_text() == before
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=body)
    assert r.status_code == 200, r.text
    last = [c[0] for c in gateway.calls if c[0] in ("stop", "reload")]
    assert last[last.index("stop") :][:2] == ["stop", "reload"]
    assert r.json()["settings"]["sbatch"]["account"] == "proj-42"
    clients = tomllib.loads(gateway.files.config.read_text())["clients"]
    assert clients[cid]["job_limits"] == {"hal": 3}
    unit = next(u for u in client.get("/api/bridges").json() if u["id"] == "hal")
    assert unit["jobs"] is True

    r = client.post("/api/bridges/hal/preview", json={"gpus_per_node": 2})
    assert r.status_code == 200, r.text
    assert "--account=proj-42" in r.json()["sbatch"] and r.json()["plan"]["gpus_per_node"] == 2
    r = client.post("/api/bridges/hal/preview", json={"nodes": 3})
    assert r.status_code == 409 and r.json()["detail"]["field"] == "nodes"
    # A request the gateway refuses, or its helper on the cluster would, is not submitted.
    for request in ({"gpus_per_node": 9}, {"nodes": 2}):
        r = client.post("/api/bridges/hal/shared", json={"request": request})
        assert r.status_code == 409 and r.json()["detail"]["field"] == next(iter(request))
    assert not any(c[0] == "shared" for c in gateway.calls)

    r = client.post("/api/bridges/hal/shared", json={"request": {"gpus_per_node": 1}})
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    assert (job["kind"], job["state"], job["request"]) == (
        "shared",
        "pending",
        {"gpus-per-node": 1},
    )
    gateway.jobs_.append(
        {
            "job_id": "job-own",
            "target": "hal",
            "kind": "own",
            "state": "submission_unknown",
            "owner": cid,
            "created_at": 1767261600.0,
        }
    )
    jobs = client.get("/api/compute/topology").json()["jobs"]
    assert [(j["kind"], j["task"], j["task_name"]) for j in jobs] == [
        ("shared", "", ""),
        ("private", node.id, "bench"),
    ]
    r = client.post("/api/compute/jobs/job-own/cancel")
    assert r.status_code == 409 and "cannot be cancelled" in r.text
    assert client.post(f"/api/compute/jobs/{job['id']}/cancel").status_code == 204
    assert gateway.jobs_[0]["state"] == "stopping"

    # The gateway refuses: the file is put back.
    before = path.read_text()
    real = gateway.reload

    async def refuse():
        raise GatewayError(400, "no")

    gateway.reload = refuse
    back = {**body, "jobs": False}
    r = client.put("/api/bridges/hal/slurm", json=back)
    assert r.status_code == 409 and "2 Slurm jobs of it go on" in r.text
    r = client.put("/api/bridges/hal/slurm", params={"confirm": True}, json=back)
    assert r.status_code == 409 and path.read_text() == before
    gateway.reload = real
