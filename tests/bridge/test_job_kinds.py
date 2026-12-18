"""A machine's job kinds: queue profiles in its own file, granted per unit in config.toml."""

from __future__ import annotations

import tomllib

import pytest
from pydantic import ValidationError

from agent_dashboard.bridge import cluster_name, queues
from agent_dashboard.bridge.clients import set_grants
from agent_dashboard.bridge.gateway import GatewayError, GatewayFiles, _load_merged
from agent_dashboard.bridge.host_setup import HostSetup, SetupError
from agent_dashboard.bridge.models import ClusterName, JobKindsUpdate
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.store import new_id

MACHINE = """[targets.rosi]
ssh_targets = ["rosi"]
client_key = "~/.config/computeMCP-gateway/container_key"

[targets.rosi.bundle]
source = "computemcp-container"
# auto-deploy = true

[targets.rosi.container]
runtime = "apptainer"
storage-root = "/scratch/me/computemcp"
image = "docker://nvidia/cuda:13.0.0-devel-ubuntu24.04"

[targets.rosi.node]
gpus = 1

[targets.rosi.slurm.sbatch]
# what every job gets
time = "01:00:00"
ntasks-per-node = 1

[targets.rosi.environments.ubuntu]
image = "docker://ubuntu:24.04"
"""
CONFIG = """include = ["systems/rosi.toml"]

[server]
port = 2222

[clients.admin]
targets = ["*"]
label = "operator"

[clients."agentdash-a-rosi.ubuntu-0001"]
token_hash = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
targets = ["rosi.ubuntu"]
label = "a"
job_limits = { "rosi.ubuntu" = 1 }
"""
GPU = {
    "name": "gpu",
    "partition": "gpu-std",
    "account": "proj-42",
    "node_cpus": 48,
    "node_gpus": 4,
    "node_memory_mib": 380000,
    "start_time": "01:00:00",
    "max_cpus": 24,
    "max_gpus": 2,
    "max_memory_mib": 190000,
    "max_time": "08:00:00",
    "units": ["rosi"],
}
CPU = {
    "name": "cpu",
    "partition": "cpu-long",
    "node_cpus": 4,
    "node_memory_mib": 16000,
    "start_time": "00:20:00",
    "max_cpus": 4,
    "max_memory_mib": 16000,
    "max_time": "04:00:00",
    "units": ["rosi.ubuntu"],
    "job_limit": 2,
}
BOTH = {"cluster": "rosi-hpc", "kinds": [GPU, CPU], "default": "gpu", "shared": "cpu"}


@pytest.fixture
def machine(tmp_path):
    files = GatewayFiles(tmp_path / "gw")
    (files.directory / "systems").mkdir(parents=True)
    files.config.write_text(CONFIG)
    path = files.directory / "systems" / "rosi.toml"
    path.write_text(MACHINE)
    return HostSetup(tmp_path / "state"), files, path


def test_a_machine_is_prepared_before_its_first_kind(machine):
    setup, files, path = machine
    assert not queues.ready(tomllib.loads(MACHINE)["targets"]["rosi"], {}, "rosi")
    old = setup.set_job_kinds(files, "rosi", JobKindsUpdate(cluster="rosi-hpc", max_jobs=4))
    assert old == MACHINE
    text = path.read_text()
    assert text.index("[targets.rosi.slurm.discovery]") < text.index("[targets.rosi.environments")
    assert "# what every job gets" in text and "# auto-deploy = true" in text
    parsed = tomllib.loads(text)
    raw = parsed["targets"]["rosi"]
    # Jobs stay what they were: no kind yet, so no budget the gateway would hold them against.
    assert raw["slurm"]["cluster-id"] == "rosi-hpc" and "resource-pool" not in raw["slurm"]
    assert raw["slurm"]["sbatch"] == {"time": "01:00:00", "ntasks-per-node": 1}
    assert raw["node"] == {"gpus": 1} and "queues" not in raw["slurm"]
    assert raw["slurm"]["discovery"]["partitions"] == ["@all-visible"]
    assert "resource_pools" not in parsed
    assert queues.ready(raw, _load_merged(files.config), "rosi")
    # Saving the same again changes nothing.
    setup.set_job_kinds(files, "rosi", JobKindsUpdate(cluster="rosi-hpc", max_jobs=4))
    assert path.read_text() == text


def test_kinds_round_trip_and_go_again(machine):
    setup, files, path = machine
    update = JobKindsUpdate.model_validate(BOTH)
    setup.set_job_kinds(files, "rosi", update)
    parsed = tomllib.loads(path.read_text())
    raw = parsed["targets"]["rosi"]
    table = raw["slurm"]
    assert (table["default-queue"], table["shared-queue"]) == ("gpu", "cpu")
    assert "shared-create" not in table
    assert table["queues"]["gpu"] == {
        "partition": "gpu-std",
        "account": "proj-42",
        "use-site-qos": True,
        "max-nodes": 1,
        "max-gpus-per-node": 2,
        "max-cpus-per-node": 24,
        "max-mem-per-node": "190000M",
        "max-time": "08:00:00",
        "default-time": "01:00:00",
        "node": {"cpus": 48, "gpus": 4, "memory": "380000M"},
        "allocation": {"single-node": "gpu-proportional", "max-nodes": 1},
    }
    assert table["queues"]["cpu"]["use-site-account"] is True
    assert table["queues"]["cpu"]["allocation"] == {
        "single-node": "cpu-proportional",
        "max-nodes": 1,
    }
    assert table["queues"]["cpu"]["node"] == {"cpus": 4, "gpus": 0, "memory": "16000M"}
    # No kind may exceed the machine's node: it becomes the largest of them.
    assert raw["node"] == {"gpus": 4, "cpus": 48, "memory": "380000M"}
    assert parsed["resource_pools"]["rosi"]["max-total-gpus"] == 8 * 4
    placed = {"rosi": ["gpu"], "rosi.ubuntu": ["cpu"]}
    back = queues.read(raw, placed, {"cpu": 2})
    assert [k.model_dump() for k in back] == [k.model_dump() for k in update.kinds]

    # A kind goes with everything below it, also what was written by hand.
    hand = path.read_text() + "\n[targets.rosi.slurm.queues.cpu.stages.sbatch]\nntasks = 1\n"
    path.write_text(hand)
    setup.set_job_kinds(
        files, "rosi", JobKindsUpdate.model_validate({**BOTH, "kinds": [GPU], "shared": ""})
    )
    table = tomllib.loads(path.read_text())["targets"]["rosi"]["slurm"]
    assert list(table["queues"]) == ["gpu"] and "shared-queue" not in table
    assert "queues.cpu" not in path.read_text()


def test_what_would_not_load_is_refused(machine):
    setup, files, path = machine
    for bad in (
        {**BOTH, "default": "fast"},
        {**BOTH, "default": ""},
        {**BOTH, "kinds": [GPU, GPU]},
        {**BOTH, "kinds": [{**GPU, "max_gpus": 8}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "max_gpus": 0}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "max_cpus": 8}], "shared": ""},
        {**BOTH, "kinds": [GPU, {**CPU, "max_cpus": 2}]},
        {**BOTH, "kinds": [{**GPU, "start_time": "09:00:00"}], "shared": ""},
        {**BOTH, "kinds": [{**GPU, "name": "GPU nodes"}], "shared": ""},
    ):
        with pytest.raises(ValidationError):
            JobKindsUpdate.model_validate(bad)
    # The cluster's name stands at the top of the table: it is changed there.
    path.write_text(MACHINE.replace("ssh_targets", 'cluster_id = "other"\nssh_targets'))
    with pytest.raises(SetupError, match="cluster_id"):
        setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate(BOTH))
    # A machine whose containers run on the login host has no job kinds.
    path.write_text(MACHINE.split("[targets.rosi.slurm.sbatch]")[0])
    with pytest.raises(SetupError, match="Slurm jobs"):
        setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate(BOTH))


def test_grants_are_set_for_the_dashboards_clients_only(machine):
    _setup, files, _path = machine
    agent = "agentdash-a-rosi.ubuntu-0001"
    grants = {
        "admin": {
            "allowed_queues": {"rosi": ["gpu"], "rosi.ubuntu": ["cpu"]},
            "shared_create": {"rosi.ubuntu": True},
            "slurm_discovery": {"rosi": ["@all-visible"]},
        },
        agent: {
            "job_limits": {"rosi.ubuntu": 1},
            "allowed_queues": {"rosi.ubuntu": ["cpu"]},
            "queue_limits": {"rosi.ubuntu": {"cpu": 2}},
            "shared_create": {"rosi.ubuntu": True},
        },
        "agentdash-gone": {"allowed_queues": {"rosi": ["gpu"]}},
    }
    assert set_grants(files.config, grants, "admin") == CONFIG
    clients = tomllib.loads(files.config.read_text())["clients"]
    assert clients["admin"] == {"targets": ["*"], "label": "operator", **grants["admin"]}
    assert clients[agent]["queue_limits"] == {"rosi.ubuntu": {"cpu": 2}}
    assert "agentdash-gone" not in clients
    assert set_grants(files.config, grants, "admin") is None
    # An empty table takes the key away.
    set_grants(files.config, {agent: {"queue_limits": {}, "shared_create": {}}}, "admin")
    assert set(tomllib.loads(files.config.read_text())["clients"][agent]) == {
        "token_hash",
        "targets",
        "label",
        "job_limits",
        "allowed_queues",
    }
    with pytest.raises(ValueError, match="not a dashboard client"):
        set_grants(files.config, {"someone": {"allowed_queues": {"rosi": ["gpu"]}}}, "admin")


def test_written_kinds_load_in_computemcp(machine, tmp_path):
    """Run where computeMCP is installed (the gateway's venv); skipped otherwise."""
    cm_config = pytest.importorskip("compute_mcp.config")
    setup, files, path = machine
    key = tmp_path / "container_key"
    key.write_text("unused")
    (tmp_path / "container_key.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI test\n")
    path.write_text(MACHINE.replace("~/.config/computeMCP-gateway/container_key", str(key)))
    files.config.write_text(CONFIG.replace("[clients.admin]", '[clients.admin]\ntoken = "t"'))
    setup.set_job_kinds(files, "rosi", JobKindsUpdate(cluster="rosi-hpc"))
    assert cm_config.load_config(files.config).targets["rosi"].slurm is not None
    setup.set_job_kinds(files, "rosi", JobKindsUpdate.model_validate(BOTH))
    set_grants(
        files.config,
        {
            "admin": {
                "allowed_queues": {"rosi": ["gpu"], "rosi.ubuntu": ["cpu"]},
                "shared_create": {"rosi.ubuntu": True},
                "slurm_discovery": {"rosi": ["@all-visible"]},
            },
            "agentdash-a-rosi.ubuntu-0001": {
                "allowed_queues": {"rosi.ubuntu": ["cpu"]},
                "queue_limits": {"rosi.ubuntu": {"cpu": 2}},
                "shared_create": {"rosi.ubuntu": True},
            },
        },
        "admin",
    )
    loaded = cm_config.load_config(files.config)
    assert set(loaded.targets["rosi.ubuntu"].slurm.queues) == {"gpu", "cpu"}


def test_the_cluster_name_counts_only_behind_the_mark():
    assert cluster_name.parse("banner\n\nm name rosi-hpc\n", "m") == ClusterName(cluster="rosi-hpc")
    assert cluster_name.parse("x name evil\n", "m") is None
    assert cluster_name.parse("m name \n", "m").problem
    assert cluster_name.parse("m name a b\n", "m").problem
    assert cluster_name.parse("m name $(reboot)\n", "m").cluster == ""


def test_job_kinds_through_the_api(client, tmp_path):
    from tests.bridge.test_environments import make_env

    services, gateway, bridge = make_env(client, tmp_path)
    files = gateway.files
    files.tokens.write_text('[tokens]\nadmin = "admin-token"\n')
    files.config.write_text(files.config.read_text() + '\n[clients.admin]\ntargets = ["*"]\n')
    path = files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text() + '\n[targets.hal.slurm.sbatch]\ntime = "01:00:00"\n')
    r = client.post("/api/bridges/hal/environments", json={"name": "cpu", "image": "ubuntu:24.04"})
    assert r.status_code == 201, r.text
    got = client.get("/api/bridges/hal/job-kinds").json()
    assert got["editable"] and not got["ready"] and got["units"] == ["hal", "hal.cpu"]
    assert client.get("/api/bridges/rosi/job-kinds").json()["editable"] is False

    async def name(files, cfg):
        return ClusterName(cluster="cluster-hal")

    bridge.read_cluster_name = name
    assert client.post("/api/bridges/hal/cluster-name").json()["cluster"] == "cluster-hal"
    r = client.put("/api/bridges/hal/job-kinds", json={"cluster": "cluster-hal"})
    assert r.status_code == 200 and r.json()["ready"] and r.json()["kinds"] == []
    clients = tomllib.loads(files.config.read_text())["clients"]
    assert clients["admin"]["slurm_discovery"] == {
        "hal": ["@all-visible"],
        "hal.cpu": ["@all-visible"],
    }

    # The partitions come over the open route of one of the machine's units.
    got = client.get("/api/bridges/hal/partitions").json()
    assert got["needs_login"] and got["partitions"] == []
    node = AgentNode(id=new_id(), name="bench", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(node))
    offers = bridge.offers()
    offers.set("hal.cpu", "dashboard", True)
    bridge.registry.save(offers)
    assert client.post(f"/api/agents/{node.id}/bridge/hal.cpu/open").status_code == 200
    (cid,) = gateway.enrolled()
    gateway.partitions_ = [
        {
            "partition": "gpu-std",
            "partition_state": "up",
            "time_limit_minutes": 2880,
            "total_nodes": 29,
            "idle_nodes": 1,
            "mixed_nodes": 28,
            "node_shapes": [
                {"cpus": 48, "memory_mib": 380000, "gpu_count": 4, "gpus": [], "count": 22}
            ],
        }
    ]
    bridge._routes_at = 0.0
    got = client.get("/api/bridges/hal/partitions").json()
    assert ("partitions", "hal.cpu") in gateway.calls
    assert got["partitions"][0]["shapes"] == [
        {"cpus": 48, "gpus": 4, "gpu_type": "", "memory_mib": 380000, "count": 22}
    ]

    kinds = [{**GPU, "units": ["hal"]}, {**CPU, "units": ["hal.cpu"]}]
    body = {**BOTH, "cluster": "cluster-hal", "kinds": kinds}
    r = client.put(
        "/api/bridges/hal/job-kinds",
        json={**body, "kinds": [{**GPU, "units": ["x"]}], "shared": ""},
    )
    assert r.status_code == 409 and "not an environment" in r.text
    r = client.put("/api/bridges/hal/job-kinds", json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert [(k["name"], k["units"], k["job_limit"]) for k in got["kinds"]] == [
        ("gpu", ["hal"], None),
        ("cpu", ["hal.cpu"], 2),
    ]
    assert (got["default"], got["shared"]) == ("gpu", "cpu")
    clients = tomllib.loads(files.config.read_text())["clients"]
    assert clients["admin"]["allowed_queues"] == {"hal": ["gpu"], "hal.cpu": ["cpu"]}
    assert clients["admin"]["shared_create"] == {"hal.cpu": True}
    # The task's client gets the kinds of its one unit.
    assert clients[cid]["allowed_queues"] == {"hal.cpu": ["cpu"]}
    assert clients[cid]["queue_limits"] == {"hal.cpu": {"cpu": 2}}
    assert clients[cid]["shared_create"] == {"hal.cpu": True}
    assert client.get("/api/bridges/hal/partitions").json()["partitions"][0]["kinds"] == ["gpu"]

    # A kind renders only where it is placed.
    r = client.post("/api/bridges/hal.cpu/preview", json={"job_kind": "cpu"})
    assert r.status_code == 200 and r.json()["sbatch"] == ["--partition=cpu-long"]
    assert client.post("/api/bridges/hal.cpu/preview", json={"job_kind": "gpu"}).status_code == 409

    # The shared job is of the machine's shared kind, with nothing asked on top; an environment
    # that kind is not placed on has none.
    r = client.post("/api/bridges/hal.cpu/shared", json={"request": {"gpus_per_node": 2}})
    assert r.status_code == 200, r.text
    assert ("preview", "hal.cpu", {}, "cpu") in gateway.calls
    assert ("shared", "hal.cpu", {}) in gateway.calls
    r = client.post("/api/bridges/hal/shared", json={})
    assert r.status_code == 409 and "No job kind for the shared job" in r.text

    # A client made afterwards gets them as well.
    other = AgentNode(id=new_id(), name="late", runtime="terok")
    services.graph.mutate(lambda s: s.add_node(other))
    assert client.post(f"/api/agents/{other.id}/bridge/hal.cpu/open").status_code == 200
    late = next(c for c in gateway.enrolled() if c != cid)
    clients = tomllib.loads(files.config.read_text())["clients"]
    assert clients[late]["allowed_queues"] == {"hal.cpu": ["cpu"]}

    # The gateway refuses: both files are put back.
    before = path.read_text(), files.config.read_text()
    real = gateway.reload

    async def refuse():
        raise GatewayError(400, "no")

    gateway.reload = refuse
    r = client.put("/api/bridges/hal/job-kinds", json={**body, "kinds": [kinds[0]], "shared": ""})
    assert r.status_code == 409 and "nothing was changed" in r.text
    assert (path.read_text(), files.config.read_text()) == before
    gateway.reload = real
