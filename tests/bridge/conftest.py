"""A network of tasks with a fake compute gateway whose files are real."""

from __future__ import annotations

import asyncio

import pytest

from agent_dashboard.domain.graph import AgentNode, GroupNode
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


OPTIONS = ("bridges.manage", "bridges.inspect")


class Managed(Net):
    """R also runs on terok, so it can have access of its own."""

    def __init__(self, client, tmp_path):
        super().__init__(client, tmp_path)
        self.hold(self.R, *OPTIONS)
        self.on_terok(self.R)
        self.mandates = self.bridge.mandates

    def hold(self, node, *options):
        """The user ticks the capability with these options in the agent's settings."""
        r = self.client.patch(
            f"/api/nodes/{node.id}",
            json={"capabilities": ["network.read", "bridges.spawn", *options]},
        )
        assert r.status_code == 200, r.text

    def on_terok(self, node):
        self.services.graph.update_agent(node.id, runtime="terok", runtime_options={"project": "p"})
        self.terok.tasks[node.id] = {
            "project": "p",
            "task_id": node.name,
            "container": f"c-{node.name}",
        }

    def settle(self):
        """Let the host's own work (reconcile, the holders' access) finish."""

        async def rest():
            await asyncio.sleep(0)
            await self.bridge.reconcile()
            await self.mandates.settled()

        self.call(rest)

    def manage(self, machine="hal", caller=None, factor=None):
        asked = self.ask(
            "bridges.manage", {"machine": machine, "reason": "T and T2 share the GPU."}, caller
        )
        r = self.approve(asked["request"], factor)
        assert r.status_code == 200 and r.json()["state"] == "done", r.text
        self.settle()
        return next(m for m in self.shown() if m["request"] == asked["request"])

    def shown(self):
        r = self.client.get("/api/compute/topology")
        assert r.status_code == 200, r.text
        return r.json()["mandates"]

    def offer(self, unit, scope, offered):
        offers = self.bridge.offers()
        offers.set(unit, scope, offered)
        self.bridge.registry.save(offers)
        self.settle()

    def open(self, agent="T", target="hal", reason="The parser benchmark", caller=None):
        return self.ask(
            "bridges.open", {"agent": agent, "target": target, "reason": reason}, caller
        )

    def close(self, agent="T", target="hal", caller=None, **args):
        return self.ask("bridges.close", {"agent": agent, "target": target, **args}, caller)

    def wants(self, unit, agent="T", reason="The GPU tests", duration="1 h"):
        node = next(a for a in self.services.graph.agents() if a.name == agent)
        return self.ask(
            "bridges.request", {"target": unit, "reason": reason, "duration": duration}, node
        )

    def mail(self, node):
        messaging = self.services.get("messaging")
        return [m for m in messaging.messages(agent=node.id) if node.id in m.recipients]

    def client_of(self, node, unit="hal"):
        return self.bridge.store.get(node.id, unit).client_id


@pytest.fixture
def net(client, tmp_path):
    return Net(client, tmp_path)


@pytest.fixture
def managed_net(client, tmp_path):
    return Managed(client, tmp_path)


@pytest.fixture(autouse=True)
def no_login(monkeypatch):
    """Saving a storage folder asks the machine for its real path: never a real one."""

    async def unknown(files, cfg, path):
        return ""

    monkeypatch.setattr("agent_dashboard.bridge.cluster.real_path", unknown)
