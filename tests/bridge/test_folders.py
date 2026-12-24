"""Folders of Slurm clusters (``folders.request``, ``folders.approve``): who may ask, who decides,
and that one decision settles the request everywhere."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities.registry import ControlDenied, ControlError
from agent_dashboard.domain.graph import GroupNode
from agent_dashboard.events import Event
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent

from .conftest import Net

ASK = ["network.read", "folders.request"]
BOTH = [*ASK, "folders.approve"]
DATA = "/project/plasma/input"


class Cluster(Net):
    """rosi runs Slurm jobs. T and T2 (in G1) may ask for folders, R (in G1) decides; T has rosi
    open and logged in."""

    def __init__(self, client, tmp_path):
        super().__init__(client, tmp_path)
        self.gateway.slurm_on("rosi")
        self.bridge._info = None
        self.folders = self.bridge.folders
        self.hold(self.T, *ASK)
        self.hold(self.T2, *ASK)
        self.hold(self.R, *BOTH)
        self.call(self.bridge.open_login, "rosi", "123456")
        self.open(self.T)

    def hold(self, node, *capabilities):
        r = self.client.patch(f"/api/nodes/{node.id}", json={"capabilities": list(capabilities)})
        assert r.status_code == 200, r.text

    def open(self, node):
        r = self.client.post(f"/api/agents/{node.id}/bridge/rosi/open", json={})
        assert r.status_code == 200, r.text

    def close(self, node):
        r = self.client.post(f"/api/agents/{node.id}/bridge/rosi/close", json={})
        assert r.status_code == 200, r.text

    def client_of(self, node):
        return self.bridge.store.get(node.id, "rosi").client_id

    def wants(self, node=None, path=DATA, access="ro", reason="The density input"):
        request_id = self.gateway.ask_folder(self.client_of(node or self.T), path, access, reason)
        self.call(self.folders.sync)
        return request_id

    def items(self):
        found = self.services.get("attention").list(open_only=True)
        return [i for i in found if i.kind == "folder"]

    def mail(self, node):
        messages = self.services.get("messaging").messages(agent=node.id)
        return [
            m.body for m in messages if node.id in m.recipients and m.body.startswith("[folders]")
        ]

    def decide(self, request_id, what="approve", **body):
        return self.client.post(f"/api/compute/folders/requests/{request_id}/{what}", json=body)

    def topology(self):
        r = self.client.get("/api/compute/topology")
        assert r.status_code == 200, r.text
        return r.json()

    def state(self, request_id):
        return self.gateway.folder_requests_[request_id]["state"]


@pytest.fixture
def net(client, tmp_path):
    return Cluster(client, tmp_path)


def test_a_request_becomes_an_attention_item_and_the_user_approves_it(net):
    request_id = net.wants(access="rw", reason="Write the\nresults")
    (item,) = net.items()
    assert item.agent == net.T.id and "read and write the folder " + DATA in item.summary
    assert "“Write the results”" in item.summary
    (shown,) = net.client.get("/api/compute/folders/requests").json()
    assert (shown["id"], shown["attention"], shown["machine"]) == (request_id, item.id, "rosi")
    net.call(net.folders.sync)
    assert len(net.items()) == 1  # read again, still the same one
    # Only reading: less than asked for is fine.
    done = net.decide(request_id, access="ro")
    assert done.status_code == 200, done.text
    assert (done.json()["state"], done.json()["approved_access"]) == ("approved", "ro")
    assert net.items() == []
    (note,) = net.mail(net.T)
    assert "the user approved" in note and "(not to write)" in note
    assert 'data_handles: ["data_' in note
    (folder,) = net.topology()["folders"]
    assert (folder["agent_name"], folder["path"], folder["access"]) == ("T", DATA, "ro")
    assert folder["approved_by_name"] == "the user"
    assert net.decide(request_id).status_code == 409


def test_approving_by_an_agent_drops_the_item(net):
    request_id = net.wants()
    (asked,) = net.mail(net.R)
    assert request_id in asked and "The density input" in asked
    listed = net.ask("folders.list", {})
    assert [(w["request"], w["agent"], w["yours"]) for w in listed["waiting"]] == [
        (request_id, "T", False)
    ]
    done = net.ask("folders.approve", {"request": request_id})
    assert (done["result"], done["path"], done["access"]) == ("approved", DATA, "ro")
    assert net.items() == [] and net.topology()["folder_requests"] == []
    assert "R approved" in net.mail(net.T)[0]
    (folder,) = net.topology()["folders"]
    assert (folder["approved_by"], folder["approved_by_name"]) == (net.R.id, "R")
    # The user comes second, and reads who was first.
    late = net.decide(request_id, "deny")
    assert late.status_code == 409 and "approved by R" in late.json()["detail"]
    with pytest.raises(ControlError, match="already approved"):
        net.ask("folders.approve", {"request": request_id})


def test_an_agent_denies_with_a_reason(net):
    request_id = net.wants()
    net.ask("folders.deny", {"request": request_id, "reason": "Use /project/shared"})
    assert net.state(request_id) == "denied" and net.items() == []
    assert "R denied" in net.mail(net.T)[0] and "Use /project/shared" in net.mail(net.T)[0]


def test_nobody_decides_on_their_own_request(net):
    net.hold(net.T, *BOTH)
    request_id = net.wants()
    for op, more in (("folders.approve", {}), ("folders.deny", {"reason": "x"})):
        with pytest.raises(ControlDenied, match="your own request"):
            net.ask(op, {"request": request_id, **more}, net.T)
    # It is shown to the user and to the other agent that decides.
    assert len(net.items()) == 1 and request_id in net.mail(net.R)[0]
    assert net.state(request_id) == "pending"
    net.ask("folders.approve", {"request": request_id})
    assert net.state(request_id) == "approved"


def test_without_the_capability_a_request_is_refused_at_once(net):
    net.hold(net.T, "network.read")
    request_id = net.wants()
    assert net.state(request_id) == "denied" and net.items() == [] and net.mail(net.R) == []
    assert "folders.request" in net.mail(net.T)[0]


def test_only_agents_with_the_capability_decide_and_only_in_their_scope(net):
    request_id = net.wants()
    with pytest.raises(ControlDenied, match="folders.approve"):
        net.ask("folders.approve", {"request": request_id}, net.T2)
    # Inside a sibling group of its own, R2 does not reach T.
    group = GroupNode(id=new_id(), name="G2")
    net.services.graph.mutate(lambda s: s.add_node(group))
    outside = add_agent(net.services, "R2", parent=group.id, capabilities=BOTH)
    with pytest.raises(ControlDenied, match="outside your scope"):
        net.ask("folders.approve", {"request": request_id}, outside)
    assert net.ask("folders.list", {}, outside)["waiting"] == []
    # The tick below means nothing without the one it belongs to.
    net.hold(net.R, "network.read", "folders.approve")
    with pytest.raises(ControlDenied, match="folders.approve"):
        net.ask("folders.approve", {"request": request_id})
    assert net.state(request_id) == "pending" and len(net.items()) == 1


def test_no_agent_hands_the_right_to_decide_out(net):
    net.hold(net.R, *BOTH, "agents.configure")
    with pytest.raises(ControlDenied, match="folders.approve"):
        net.ask("agents.configure", {"node": "T", "capabilities": BOTH})


def test_nobody_gives_more_than_was_asked_for(net):
    request_id = net.wants(access="ro")
    with pytest.raises(ControlDenied, match="reading only"):
        net.ask("folders.approve", {"request": request_id, "access": "rw"})
    assert net.decide(request_id, access="rw").status_code == 409
    assert net.state(request_id) == "pending"


def test_a_closed_login_leaves_the_request_waiting(net):
    request_id = net.wants()
    net.gateway._set_route("rosi", state="disconnected")
    answer = net.decide(request_id)
    assert answer.status_code == 409 and "login to rosi is not open" in answer.json()["detail"]
    with pytest.raises(ControlError, match="login to rosi"):
        net.ask("folders.approve", {"request": request_id})
    assert len(net.items()) == 1 and net.state(request_id) == "pending"
    net.gateway._set_route("rosi", state="connected")
    assert net.decide(request_id).status_code == 200


def test_a_request_cancelled_or_decided_at_the_gateway_leaves_the_list(net):
    first, second = net.wants(), net.wants(path="/project/b")
    net.gateway._decide_folder(first, "cancelled", "", net.client_of(net.T))
    net.gateway._decide_folder(second, "denied", "by hand", "admin")
    # The user presses the button on what is gone.
    assert "already cancelled" in net.decide(first).json()["detail"]
    assert net.items() == []
    assert ["by hand" in m for m in net.mail(net.T)] == [True]


def test_closing_the_bridge_ends_requests_and_folders(net):
    given = net.wants()
    net.decide(given)
    waiting = net.wants(path="/project/b")
    net.close(net.T)
    assert net.state(waiting) == "cancelled" and net.items() == []
    assert net.folders.get(waiting).state == "ended"
    assert net.topology()["folders"] == []


def test_a_deleted_agent_leaves_no_request(net):
    waiting = net.wants()
    assert net.client.delete(f"/api/nodes/{net.T.id}").status_code in (200, 204)
    net.call(net.bridge.reconcile)
    net.call(net.folders.sync)
    assert net.state(waiting) == "cancelled" and net.folders.pending() == []
    assert net.items() == []


def test_the_user_gives_and_takes_back_a_folder(net):
    body = {"agent": net.T.id, "unit": "rosi", "path": "/project/link", "access": "rw"}
    net.gateway.links["/project/link"] = "/project/real"
    made = net.client.post("/api/compute/folders", json=body)
    assert made.status_code == 201, made.text
    assert made.json()["path"] == "/project/real" and "the user gave you" in net.mail(net.T)[0]
    for change, why in (
        ({"agent": net.T2.id}, "does not have rosi open"),
        ({"unit": "hal"}, "does not run Slurm jobs"),
    ):
        refused = net.client.post("/api/compute/folders", json={**body, **change})
        assert refused.status_code == 409 and why in refused.json()["detail"]
    assert net.client.post("/api/compute/folders", json={**body, "path": "a"}).status_code == 422
    net.gateway.jobs_ = [{"job_id": "j", "target": "rosi", "state": "ready", "owner": "x"}]
    done = net.client.post(f"/api/compute/folders/{made.json()['id']}/revoke")
    assert done.json() == {"running": 1}
    assert net.topology()["folders"] == []
    assert net.client.post(f"/api/compute/folders/{made.json()['id']}/revoke").status_code == 404


def test_a_link_is_named_to_the_agent_that_approves_and_it_may_revoke(net):
    net.gateway.links[DATA] = "/home/me/private"
    done = net.ask("folders.approve", {"request": net.wants()})
    assert done["path"] == "/home/me/private" and "leads to" in done["note"]
    with pytest.raises(ControlDenied, match="folders.approve"):
        net.ask("folders.revoke", {"folder": done["folder"], "reason": "x"}, net.T2)
    net.ask("folders.revoke", {"folder": done["folder"], "reason": "Not that one"})
    assert "Not that one" in net.mail(net.T)[0] + net.mail(net.T)[-1]
    assert net.ask("folders.list", {})["folders"] == []


def test_a_call_of_the_tool_shows_the_request_at_once(net):
    ran = []
    net.folders.soon = ran.append

    def event(kind, **data):
        net.folders.on_event(
            Event(
                type="session.event",
                ts="",
                data={"agent": net.T.id, "kind": kind, "data": {"id": "1", **data}},
            )
        )

    event("tool_call", title="mcp__compute-rosi__computeMCP_data_requests", status="completed")
    event("tool_call", title="mcp__compute-rosi__computeMCP_data_request", status="pending")
    event("tool_update", status="in_progress")
    assert ran == []
    event("tool_update", status="completed")
    event("tool_update", status="completed")
    assert ran == [net.folders.sync]


def test_what_agents_read(net):
    def text(node):
        return net.call(net.bridge.instructions, net.agent(node))

    asks = text(net.T)
    assert "computeMCP_data_request" in asks and "The user or R decides" in asks
    assert "folders.approve" not in asks
    decides = text(net.R)
    assert "Deciding on folders" in decides and "you cannot approve them" in decides
    net.hold(net.T, "network.read")
    assert "You may not ask for other folders" in text(net.T)


def test_the_gateway_is_not_asked_without_a_cluster_and_may_be_down(net):
    net.wants()
    net.gateway.up = False
    net.call(net.folders.sync)
    assert len(net.items()) == 1  # nothing is lost while it does not answer
    net.gateway.up = True
    net.decide(net.folders.pending()[0].id, "deny")
    net.close(net.T)
    calls = []

    async def asked():
        calls.append(1)
        return []

    net.gateway.folder_requests = asked
    net.call(net.folders.sync)
    assert calls == []


def test_a_running_agent_reads_what_it_may_do_now(net, monkeypatch):
    renewed = []

    async def reinstall(agent_id):
        renewed.append(agent_id)

    monkeypatch.setattr(net.services.sessions, "is_running", lambda agent_id: True)
    monkeypatch.setattr(net.services.sessions, "reinstall_instructions", reinstall)
    net.hold(net.T, "network.read")
    net.hold(net.T, "network.read", "tasks.spawn")  # not about folders
    net.call(net.folders.sync)
    assert renewed == [net.T.id]
