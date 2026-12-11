"""Agents asking the host for bridges (``bridges.spawn``, PLAN.md 7.2): every request waits for
the user, and exactly what was approved is done. A fake gateway whose files are real."""

from __future__ import annotations

import asyncio

import pytest

from agent_dashboard.bridge import requests as bridge_requests
from agent_dashboard.bridge.requests import RequestConflict
from agent_dashboard.capabilities import ControlDenied
from agent_dashboard.domain.graph import AgentNode, AgentOptions, GroupNode
from agent_dashboard.runtime.base import RuntimeStatus
from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.store import new_id
from agent_dashboard.testing import FakeComputeGateway, add_agent


class FakeTerok(FakeRuntime):
    name = "terok"

    def __init__(self, config):
        super().__init__(config)
        self.tasks: dict[str, dict] = {}

    def task_info(self, agent):
        return self.tasks.get(agent.id)

    async def status(self, agent):
        return RuntimeStatus(state="running")  # type: ignore[arg-type]


class Net:
    """A group G1 with the requester R and the terok tasks T and T2; the terok task X outside
    G1, so outside R's scope. hal and rosi (second factor) are offered to G1 only."""

    def __init__(self, client, tmp_path):
        self.client = client
        self.services = services = client.app.state.services
        self.terok = FakeTerok(services.config)
        services.runtimes.register(self.terok)
        self.gateway = FakeComputeGateway(
            tmp_path / "gw", {"hal": {}, "rosi": {"interactive_auth": True}}, own_files=True
        )
        self.bridge = services.get("bridge")
        self.bridge.gateway, self.bridge._info = self.gateway, None

        async def has_kit(container):
            return True

        self.bridge.container_has_kit = has_kit  # type: ignore[method-assign]
        group = GroupNode(id=new_id(), name="G1")
        services.graph.mutate(lambda s: s.add_node(group))
        self.group = group
        self.R = add_agent(
            services, "R", parent=group.id, capabilities=["network.read", "bridges.spawn"]
        )
        self.T = self.task("T", group.id)
        self.T2 = self.task("T2", group.id)
        self.X = self.task("X", None)
        offers = self.bridge.offers()
        for unit in ("hal", "rosi"):
            offers.set(unit, f"node:{group.id}", True)
        self.bridge.registry.save(offers)

    def task(self, name, parent):
        node = AgentNode(
            id=new_id(), name=name, parent=parent, runtime="terok", runtime_options={"project": "p"}
        )
        self.services.graph.mutate(lambda s: s.add_node(node))
        self.terok.tasks[node.id] = {"project": "p", "task_id": name, "container": f"c-{name}"}
        return node

    def call(self, fn, *args):
        return self.client.portal.call(fn, *args)

    def ask(self, op, args, caller=None):
        control = self.services.get("control")
        return self.call(control.handle, (caller or self.R).id, op, args)

    def agent(self, node):
        return self.services.graph.get_agent(node.id)

    def items(self):
        return [
            i for i in self.services.get("attention").list(open_only=True) if i.kind == "bridge"
        ]

    def notes(self, node=None):
        messaging = self.services.get("messaging")
        return [
            m.body
            for m in messaging.messages(agent=(node or self.R).id)
            if m.sender == "user" and m.body.startswith("[bridges]")
        ]

    def approve(self, request_id, factor=None):
        body = {"factor": factor} if factor else {}
        return self.client.post(f"/api/bridge/requests/{request_id}/approve", json=body)

    def requests(self):
        r = self.client.get("/api/bridge/requests")
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def net(client, tmp_path):
    return Net(client, tmp_path)


def open_hal(net, agent="T", reason="The parser benchmark needs the NVIDIA GPU for an hour."):
    return net.ask("bridges.open", {"agent": agent, "target": "hal", "reason": reason})


def test_a_request_waits_for_the_user_and_approval_opens_exactly_that(net):
    asked = open_hal(net)
    assert asked["result"] == "waiting for the user" and "Do not raise a blocker" in asked["note"]
    # Nothing is open, nothing connected, one attention item that says all of it.
    assert net.agent(net.T).bridge_targets == [] and net.gateway.enrolled() == []
    assert not [c for c in net.gateway.calls if c[0] == "connect"]
    (item,) = net.items()
    assert item.agent == net.R.id
    for part in ("R asks to open the bridge hal", "for T", "second factor", "NVIDIA GPU"):
        assert part in item.summary
    (req,) = net.requests()
    assert (req["state"], req["action"], req["for_agent"], req["attention"]) == (
        "pending",
        "open",
        net.T.id,
        item.id,
    )
    r = net.approve(asked["request"])
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "done"
    assert net.agent(net.T).bridge_targets == ["hal"] and len(net.gateway.enrolled()) == 1
    assert net.items() == []
    (note,) = net.notes()
    assert "approved" in note and "hal is open for T" in note


def test_only_offered_bridges_in_scope_can_be_asked_for(net):
    offers = net.bridge.offers()
    offers.set("hal", f"node:{net.T2.id}", False)
    net.bridge.registry.save(offers)
    with pytest.raises(ControlDenied, match="Only the user offers bridges"):
        open_hal(net, agent="T2")
    with pytest.raises(ControlDenied, match="outside your scope"):
        open_hal(net, agent="X")
    with pytest.raises(ControlDenied, match="no bridge 'nowhere'"):
        net.ask("bridges.open", {"agent": "T", "target": "nowhere", "reason": "x"})
    # Without the capability the operation is refused, and the user alone grants it.
    with pytest.raises(ControlDenied, match="only the user"):
        net.ask("bridges.open", {"agent": "T", "target": "hal", "reason": "x"}, caller=net.T2)
    assert net.items() == [] and net.requests() == []


def test_list_shows_what_may_be_asked_for(net):
    listed = net.ask("bridges.list", {})
    names = [a["name"] for a in listed["agents"]]
    assert names == ["R", "T", "T2"]  # X is outside the scope
    t = next(a for a in listed["agents"] if a["name"] == "T")
    assert [(b["id"], b["open"]) for b in t["bridges"]] == [("hal", False), ("rosi", False)]
    assert [m["id"] for m in listed["machines"]] == ["hal", "rosi"]
    assert listed["pending"] == []
    open_hal(net)
    assert [p["action"] for p in net.ask("bridges.list", {})["pending"]] == ["open"]


def test_a_duplicate_returns_the_pending_request_and_the_budget_is_small(net):
    first = open_hal(net)
    again = open_hal(net, reason="other words")
    assert again["request"] == first["request"] and again["result"].startswith("already")
    assert len(net.items()) == 1
    net.ask("bridges.open", {"agent": "T", "target": "rosi", "reason": "Slurm"})
    net.ask("bridges.open", {"agent": "T2", "target": "hal", "reason": "GPU"})
    with pytest.raises(ControlDenied, match="already wait for the user"):
        net.ask("bridges.open", {"agent": "T2", "target": "rosi", "reason": "Slurm"})


def test_rejection_is_told_and_the_same_request_waits_for_new_facts(net):
    asked = open_hal(net)
    r = net.client.post(f"/api/bridge/requests/{asked['request']}/reject")
    assert r.status_code == 200 and r.json()["state"] == "rejected"
    assert net.items() == [] and net.agent(net.T).bridge_targets == []
    assert "rejected" in net.notes()[0]
    with pytest.raises(ControlDenied, match="rejected this very request"):
        open_hal(net)
    assert open_hal(net, reason="The CPU run took 9 h; the GPU needs 20 min.")["request"]


def test_a_changed_world_makes_the_request_stale(net):
    asked = open_hal(net)
    offers = net.bridge.offers()
    offers.set("hal", f"node:{net.group.id}", False)  # the user withdrew the offer meanwhile
    net.bridge.registry.save(offers)
    r = net.approve(asked["request"])
    assert r.status_code == 200 and r.json()["state"] == "stale"
    assert "not offered" in r.json()["error"]
    assert net.agent(net.T).bridge_targets == [] and net.gateway.enrolled() == []
    assert "was not done" in net.notes()[0]
    # The requester lost the capability.
    offers.set("hal", f"node:{net.group.id}", True)
    net.bridge.registry.save(offers)
    asked = open_hal(net, reason="again, with the offer back")
    net.services.graph.update_agent(net.R.id, capabilities=["network.read"])
    assert net.approve(asked["request"]).json()["state"] == "stale"


def test_two_approvals_act_once(net):
    asked = open_hal(net)
    approve = net.bridge.requests.approve

    async def both():
        return await asyncio.gather(
            approve(asked["request"]), approve(asked["request"]), return_exceptions=True
        )

    first, second = net.call(both)
    assert first.state == "done" and isinstance(second, RequestConflict)
    assert net.approve(asked["request"]).status_code == 409
    assert len(net.notes()) == 1


def test_an_interrupted_request_is_failed_at_startup_never_repeated(net):
    asked = open_hal(net)
    requests = net.bridge.requests
    req = requests._claim(asked["request"], "approved")
    requests.resume()
    assert requests.get(req.id).state == "failed"
    assert net.agent(net.T).bridge_targets == [] and "stopped" in net.notes()[0]


def test_the_factor_is_used_once_and_kept_nowhere(net):
    asked = net.ask("bridges.open", {"agent": "T", "target": "rosi", "reason": "Slurm"})
    (req,) = net.requests()
    assert req["needs_factor"] is True
    r = net.approve(asked["request"], factor="123456")
    assert r.status_code == 200 and r.json()["state"] == "done", r.text
    assert ("connect", "rosi", "123456") in net.gateway.calls
    stored = net.services.store.query("SELECT data FROM bridge_requests")
    assert all("123456" not in row["data"] for row in stored)
    assert "123456" not in r.text
    # Without a factor the bridge is open and the login blocker takes over.
    asked = net.ask("bridges.open", {"agent": "T2", "target": "rosi", "reason": "Slurm"})
    net.gateway.routes["rosi"]["state"] = "disconnected"
    net.bridge._routes_at = 0.0
    done = net.approve(asked["request"]).json()
    assert done["state"] == "done" and "second factor" in done["result"]
    blockers = net.services.get("attention").list(open_only=True, agent=net.T2.id)
    assert any("second factor" in i.summary for i in blockers)


def test_create_offers_at_the_task_only_and_opens_it(net):
    args = {
        "machine": "hal",
        "name": "ROCm",
        "image": "rocm/dev:7",
        "gpus": ["amd"],
        "idle_stop": 3600,
        "for_agent": "T",
        "reason": "HIP port needs an AMD toolchain",
    }
    asked = net.ask("bridges.create", args)
    assert asked["target"] == "hal.rocm"
    (item,) = net.items()
    for part in ("add the environment ROCm", "rocm/dev:7", "amd", "offer it to T only", "open it"):
        assert part in item.summary
    assert "hal.rocm" not in net.gateway.files.targets()  # nothing before the approval
    r = net.approve(asked["request"])
    assert r.status_code == 200 and r.json()["state"] == "done", r.text
    assert "hal.rocm" in net.gateway.files.targets()
    assert net.bridge.offers().entries["hal.rocm"] == {f"node:{net.T.id}": True}
    assert net.agent(net.T).bridge_targets == ["hal.rocm"]
    assert net.bridge.registry.made_for("hal.rocm") == net.T.id
    # Free text that would reach a command is refused by the user's own checks.
    with pytest.raises(Exception, match="image"):
        net.ask("bridges.create", {**args, "name": "x", "image": "a b;rm -rf /"})
    with pytest.raises(Exception, match="unknown argument"):
        net.ask("bridges.create", {**args, "name": "y", "host": "evil"})
    # Only on a machine whose bridges the agent is offered.
    with pytest.raises(ControlDenied, match="outside your scope"):
        net.ask("bridges.create", {**args, "name": "z", "for_agent": "X"})


def test_delete_only_what_a_request_made(net):
    made = net.client.post("/api/bridges/hal/environments", json={"name": "Mine"})
    assert made.status_code == 201, made.text
    for target in ("hal", "hal.mine"):
        with pytest.raises(ControlDenied, match="only the user removes it"):
            net.ask("bridges.delete", {"target": target, "reason": "unused"})
    asked = net.ask(
        "bridges.create", {"machine": "hal", "name": "Tmp", "for_agent": "T", "reason": "a"}
    )
    assert net.approve(asked["request"]).json()["state"] == "done"
    gone = net.ask("bridges.delete", {"target": "hal.tmp", "reason": "the run is over"})
    (item,) = net.items()
    assert "remove the environment" in item.summary and "closing it for T" in item.summary
    assert "hal.tmp" in net.gateway.files.targets()
    assert net.approve(gone["request"]).json()["state"] == "done"
    assert "hal.tmp" not in net.gateway.files.targets()
    assert net.bridge.registry.made_for("hal.tmp") is None
    assert "hal.mine" in net.gateway.files.targets()


def test_close_by_a_holder_without_approval(net):
    net.client.post(f"/api/agents/{net.T.id}/bridge/hal/open")
    done = net.ask("bridges.close", {"agent": "T", "target": "hal"})
    assert done["targets"]["hal"]["wanted"] is False and net.items() == []
    with pytest.raises(ControlDenied, match="bridges.spawn"):
        net.ask("bridges.close", {"agent": "T", "target": "hal"}, caller=net.T2)


def test_no_agent_grants_bridges_spawn_or_spawns_a_preset_with_it(net):
    services = net.services
    services.get("skills").seed_builtins()
    orchestrator = add_agent(
        services,
        "O",
        capabilities=["attention.manage", "bridges.spawn"],
        options=AgentOptions(manager=True),
    )
    with pytest.raises(ControlDenied, match="only the user does"):
        net.ask("agents.configure", {"node": "T", "capabilities": ["bridges.spawn"]}, orchestrator)
    with pytest.raises(ControlDenied, match="only the user does"):
        net.ask("tasks.spawn", {"preset": "bridge-operator", "start": False}, orchestrator)
    # Not even a holder with agents.configure passes it on.
    services.graph.update_agent(
        net.R.id, capabilities=["network.read", "bridges.spawn", "agents.configure"]
    )
    with pytest.raises(ControlDenied, match="only the user does"):
        net.ask("agents.configure", {"node": "T", "capabilities": ["bridges.spawn"]})
    # The user grants it on any agent; it is off in every preset but the Bridge operator.
    r = net.client.patch(f"/api/nodes/{net.T.id}", json={"capabilities": ["bridges.spawn"]})
    assert r.status_code == 200, r.text
    presets = {p["id"]: p for p in net.client.get("/api/presets").json()}
    assert [p for p, v in presets.items() if "bridges.spawn" in v["capabilities"]] == [
        "bridge-operator"
    ]


def test_holders_are_told_how_to_ask(net):
    text = net.call(net.bridge.instructions, net.agent(net.R))
    assert "bridges.list" in text and "waits for the user" in text and "smallest" in text
    plain = net.call(net.bridge.instructions, net.agent(net.T))
    assert "bridges.open" not in plain and "anet blocker" in plain


def test_reason_is_clipped():
    assert len(bridge_requests.clean_reason("x " * 2000)) == bridge_requests.REASON_LIMIT


def test_on_a_slurm_machine_open_shows_the_jobs_and_create_is_the_users(net):
    path = net.gateway.files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text() + '\n[targets.hal.slurm.sbatch]\npartition = "gpu"\n')
    net.call(net.gateway.reload)
    net.bridge._info = None
    net.bridge.registry.set_job_limit("hal", 2)
    with pytest.raises(ControlDenied, match="Slurm jobs"):
        net.ask("bridges.create", {"machine": "hal", "name": "Cu", "for_agent": "T", "reason": "a"})
    listed = net.ask("bridges.list", {})
    assert [m["id"] for m in listed["machines"]] == ["rosi"]
    t = next(a for a in listed["agents"] if a["name"] == "T")
    assert next(b for b in t["bridges"] if b["id"] == "hal")["slurm_jobs"] == 2
    asked = open_hal(net)
    (item,) = net.items()
    assert "Slurm jobs" in item.summary and "up to 2 private jobs" in item.summary
    # The user changed the limit meanwhile: not what was approved.
    net.bridge.registry.set_job_limit("hal", 4)
    r = net.approve(asked["request"]).json()
    assert r["state"] == "stale" and "Slurm settings" in r["error"]
    assert net.agent(net.T).bridge_targets == []
