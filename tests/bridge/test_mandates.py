"""Agents that manage bridges (``bridges.spawn``, PLAN.md 7.2) under a mandate the user approved
once per machine: what it allows, what ends it, and what stays the user's."""

from __future__ import annotations

import asyncio
import time

import pytest

from agent_dashboard.bridge.registry import node_scope
from agent_dashboard.capabilities import ControlDenied
from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.testing import add_agent, await_until

OPTIONS = ("bridges.manage", "bridges.inspect")


@pytest.fixture
def net(managed_net):
    return managed_net


def test_without_a_mandate_opening_is_refused_and_one_approval_allows_it(net):
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open()
    asked = net.ask("bridges.manage", {"machine": "hal", "reason": "T and T2 share the GPU."})
    (item,) = net.items()
    for part in ("R asks to manage", "hal", "without asking you again", "its own access", "G1"):
        assert part in item.summary
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open()  # asking is not having
    assert net.approve(asked["request"]).json()["state"] == "done"
    assert net.items() == []
    done = net.open()
    assert done["result"] == "open" and net.agent(net.T).bridge_targets == ["hal"]
    net.open("T2", reason="Its tests")
    assert net.items() == [] and len(net.requests()) == 1  # no further question to the user
    # The machine is the limit: another one needs its own mandate.
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open(target="rosi")


def test_a_mandate_covers_offered_units_of_agents_in_scope_only(net):
    net.manage()
    net.offer("hal", node_scope(net.T2.id), False)
    with pytest.raises(ControlDenied, match="Only the user offers bridges"):
        net.open("T2")
    net.offer("hal", node_scope(net.X.id), True)
    with pytest.raises(ControlDenied, match="outside your scope"):
        net.open("X")
    # Creating an environment still waits for the user.
    asked = net.ask(
        "bridges.create", {"machine": "hal", "name": "Tmp", "for_agent": "T", "reason": "a"}
    )
    assert asked["result"] == "waiting for the user"


def test_a_mandate_covers_more_capable_agents_in_scope_too(net):
    lead = add_agent(net.services, "Lead", parent=net.group.id, options=AgentOptions(manager=True))
    repos = add_agent(net.services, "Repos", parent=net.group.id, capabilities=["repos.manage"])
    for node in (lead, repos):
        net.on_terok(node)
    # Without a mandate the rule of every other operation decides.
    for agent in ("Lead", "Repos"):
        with pytest.raises(ControlDenied, match="bridges.manage"):
            net.open(agent)
        with pytest.raises(ControlDenied, match="manager|hold"):
            net.close(agent, reason="T waits")
        with pytest.raises(ControlDenied, match="anet blocker"):
            net.wants("hal", agent)
    net.manage()
    for agent in ("Lead", "Repos"):
        assert net.wants("hal", agent)["manager"] == "R"
        assert net.open(agent)["result"] == "open"
        (unit,) = net.ask("bridges.usage", {})["machines"][0]["units"]
        assert agent in [o["agent"] for o in unit["open"]]
        assert net.close(agent, reason="done")["result"] == "closed"
        # Other operations keep their rule.
        with pytest.raises(ControlDenied, match="manager|hold"):
            net.ask(
                "bridges.create",
                {"machine": "hal", "name": "Tmp", "for_agent": agent, "reason": "a"},
            )
    for op in (net.open, net.close):
        with pytest.raises(ControlDenied, match="outside your scope"):
            op("X", reason="x")


def test_a_mandate_that_is_over_but_not_ended_makes_room_for_a_new_one(net):
    net.manage()
    (old,) = net.mandates._stored()
    old.scope = node_scope("elsewhere")
    net.mandates._save(old)
    assert net.manage()["state"] == "active"
    assert [m["state"] for m in net.shown()] == ["active", "ended"]


def test_own_access_follows_offers_and_is_no_offer(net):
    before = net.bridge.offers().entries
    mandate = net.manage()
    assert net.agent(net.R).bridge_targets == ["hal"] and mandate["access"] == ["hal"]
    made = net.client.post("/api/bridges/hal/environments", json={"name": "Rocm"})
    assert made.status_code == 201, made.text
    net.settle()
    assert net.agent(net.R).bridge_targets == ["hal"]  # offered to nobody in the scope yet
    net.offer("hal.rocm", node_scope(net.T.id), True)
    assert net.agent(net.R).bridge_targets == ["hal", "hal.rocm"]
    net.offer("hal.rocm", node_scope(net.T.id), False)
    assert net.agent(net.R).bridge_targets == ["hal"]
    # Its own agent leaving the scope takes it along.
    net.offer("hal", node_scope(net.group.id), False)
    assert net.agent(net.R).bridge_targets == [] and net.shown()[0]["state"] == "active"
    net.offer("hal", node_scope(net.group.id), True)
    assert net.bridge.offers().entries == before  # nothing was stored as an offer
    (unit,) = [u for u in net.client.get("/api/bridges").json() if u["id"] == "hal"]
    assert [(t["name"], t["by_mandate"]) for t in unit["open"]] == [("R", True)]


def test_a_move_or_a_lost_capability_ends_it_but_not_the_agents_bridges(net):
    net.manage()
    net.open()
    move = f"/api/nodes/{net.R.id}/move"
    r = net.client.post(move, json={"parent": None})
    assert r.status_code == 409 and "hal for R" in r.text and "manage" in r.text
    r = net.client.post(move, json={"parent": None, "close_bridges": True})
    assert r.status_code == 200, r.text
    net.settle()
    (gone,) = net.shown()
    assert gone["state"] == "ended" and "moved" in gone["end_reason"]
    assert net.agent(net.R).bridge_targets == [] and net.agent(net.T).bridge_targets == ["hal"]
    # Moving back does not bring it back.
    assert net.client.post(move, json={"parent": net.group.id}).status_code == 200
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open("T2")
    net.manage()
    net.client.patch(f"/api/nodes/{net.R.id}", json={"capabilities": ["network.read"]})
    net.settle()
    assert "bridges.spawn" in net.shown()[0]["end_reason"]
    assert net.agent(net.R).bridge_targets == []


def test_revoke_machine_removal_and_deletion_end_it(net):
    mandate = net.manage()
    net.open()
    r = net.client.post(f"/api/bridge/mandates/{mandate['id']}/revoke")
    assert r.status_code == 200 and r.json()["state"] == "ended", r.text
    assert net.agent(net.R).bridge_targets == [] and net.agent(net.T).bridge_targets == ["hal"]
    assert net.client_of(net.R) not in net.gateway.enrolled()
    assert net.client_of(net.T) in net.gateway.enrolled()
    assert any("ended" in n for n in net.notes())
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open("T2")
    net.manage()
    assert net.client.delete("/api/bridges/hal").status_code == 200
    assert "removed" in net.shown()[0]["end_reason"]
    net.manage("rosi", factor="123456")
    assert net.client.delete(f"/api/nodes/{net.R.id}").status_code in (200, 204)
    net.settle()
    assert all(m["state"] == "ended" for m in net.shown())
    assert net.gateway.enrolled() == []


def test_two_approvals_make_one_mandate_and_a_moved_asker_makes_it_stale(net):
    asked = net.ask("bridges.manage", {"machine": "hal", "reason": "share"})
    approve = net.bridge.requests.approve

    async def both():
        return await asyncio.gather(
            approve(asked["request"]), approve(asked["request"]), return_exceptions=True
        )

    net.call(both)
    assert len(net.shown()) == 1
    with pytest.raises(ControlDenied, match="already manage"):
        net.ask("bridges.manage", {"machine": "hal", "reason": "again"})
    asked = net.ask("bridges.manage", {"machine": "rosi", "reason": "share"})
    net.services.graph.mutate(lambda s: s.move(net.R.id, None, None))
    stale = net.approve(asked["request"], "123456").json()
    assert stale["state"] == "stale" and len(net.shown()) == 1


def test_the_login_factor_is_passed_once_and_a_later_one_is_the_users(net):
    net.ask("bridges.manage", {"machine": "rosi", "reason": "share"})
    (req,) = net.requests()
    assert req["needs_factor"] is True
    net.approve(req["id"], "123456")
    net.settle()
    assert net.agent(net.R).bridge_targets == ["rosi"]
    assert [c for c in net.gateway.calls if c[2:] == ("123456",)] == [("connect", "rosi", "123456")]
    assert "123456" not in str(net.shown())
    net.gateway.routes["rosi"]["state"] = "disconnected"
    net.bridge._routes_at = 0.0
    done = net.open(target="rosi")
    assert "second factor" in done["note"]
    blockers = net.services.get("attention").list(open_only=True, agent=net.T.id)
    assert any("second factor" in i.summary for i in blockers)


def test_closing_gives_the_reason_and_spares_running_work(net):
    net.manage()
    net.open()
    with pytest.raises(ControlDenied, match="reason"):
        net.close()
    client = net.client_of(net.T)
    net.gateway.clients_[client]["sessions"] = [
        {"session_id": "s1", "target": "hal", "idle": 12.0, "closed": False}
    ]
    with pytest.raises(ControlDenied, match="live session"):
        net.close(reason="T2 waits")
    assert net.agent(net.T).bridge_targets == ["hal"]
    net.gateway.clients_[client]["sessions"] = []
    net.gateway.jobs_.append(
        {"job_id": "j1", "target": "hal", "owner": client, "state": "running", "kind": "private"}
    )
    with pytest.raises(ControlDenied, match="Slurm job"):
        net.close(reason="T2 waits")
    with pytest.raises(ControlDenied, match="reason"):
        net.close(force=True)
    done = net.close(reason="T2 waits, T agreed", force=True)
    assert "Slurm job" in done["ended"][0] and net.agent(net.T).bridge_targets == []
    note = net.mail(net.T)[-1]
    assert note.sender == net.R.id and "T2 waits, T agreed" in note.body
    actions = net.shown()[0]["actions"]
    newest = actions[0]
    assert (newest["action"], newest["agent"], newest["unit"], newest["forced"]) == (
        "close",
        net.T.id,
        "hal",
        True,
    )
    assert [a["action"] for a in actions if a["agent"] == net.T.id] == ["close", "open"]
    assert net.items() == []


def test_agents_ask_the_nearest_holder_with_a_mandate(net):
    with pytest.raises(ControlDenied, match="anet blocker"):
        net.wants("hal")
    assert "anet blocker" in net.call(net.bridge.instructions, net.agent(net.T))
    net.manage()
    text = net.call(net.bridge.instructions, net.agent(net.T))
    assert "bridges.request" in text and "R" in text
    asked = net.wants("hal")
    assert asked["manager"] == "R"
    (message,) = [m for m in net.mail(net.R) if m.sender == net.T.id]  # no edge between them
    assert "The GPU tests" in message.body and "1 h" in message.body
    with pytest.raises(ControlDenied, match="already asked"):
        net.wants("hal")
    with pytest.raises(ControlDenied, match="anet blocker"):
        net.wants("rosi")  # no mandate there
    usage = net.ask("bridges.usage", {})
    (unit,) = usage["machines"][0]["units"]
    assert [w["agent"] for w in unit["waiting"]] == ["T"]
    net.open()
    (unit,) = net.ask("bridges.usage", {})["machines"][0]["units"]
    assert unit["waiting"] == []


def test_a_request_is_declined_with_a_reason(net):
    net.manage()
    net.wants("hal")
    done = net.close(reason="The GPU is taken until noon")
    assert done["result"] == "declined" and "until noon" in net.mail(net.T)[-1].body
    with pytest.raises(ControlDenied, match="already asked"):
        net.wants("hal")


def test_usage_says_what_is_known_and_unknown_otherwise(net):
    net.manage()
    net.open()
    (unit,) = net.ask("bridges.usage", {})["machines"][0]["units"]
    use = next(o for o in unit["open"] if o["agent"] == "T")
    assert use["last_use"] == "unknown" and use["since"] != "unknown"
    assert next(o for o in unit["open"] if o["agent"] == "R")["own_access"] is True
    sessions = net.services.sessions
    call = {"id": "c1", "title": "mcp__compute-hal__exec", "status": "in_progress"}

    async def record(kind, data):
        sessions.record(net.T.id, "s", SessionEvent(kind=kind, data=data))

    net.call(record, "tool_call", call)
    (unit,) = net.ask("bridges.usage", {})["machines"][0]["units"]
    use = next(o for o in unit["open"] if o["agent"] == "T")
    assert use["last_use"] != "unknown" and use["calls_running"] == 1
    with pytest.raises(ControlDenied, match="call is running"):
        net.close(reason="T2 waits")
    net.call(record, "tool_update", {"id": "c1", "status": "completed"})
    assert net.close(reason="T is done")["result"] == "closed"
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.ask("bridges.usage", {}, net.T)


def test_a_mandate_outlives_a_restart_and_an_interrupted_approval_is_settled(net):
    net.manage()
    net.open()
    net.wants("hal", "T2")
    # What a new process starts with: the stored state only.
    from agent_dashboard.bridge.mandates import Mandates
    from agent_dashboard.bridge.requests import BridgeRequests

    net.bridge.mandates = net.mandates = Mandates(net.services, net.bridge)
    net.bridge.requests = BridgeRequests(net.services, net.bridge)
    net.call(net.mandates.resume)
    net.settle()
    assert net.agent(net.R).bridge_targets == ["hal"]
    assert net.open("T2")["result"] == "open"
    # An approval taken but not carried out is not repeated; one whose mandate exists is done.
    asked = net.ask("bridges.manage", {"machine": "rosi", "reason": "share"})
    req = net.bridge.requests._claim(asked["request"], "approved")
    net.call(lambda: _sync(net.bridge.requests.resume))
    assert net.bridge.requests.get(req.id).state == "failed"
    assert [m["machine"] for m in net.shown()] == ["hal"]


async def _sync(fn):
    return fn()


def test_two_holders_act_each_under_their_own_mandate(net):
    other = add_agent(net.services, "R2", capabilities=["bridges.spawn", *OPTIONS])
    net.on_terok(other)
    mine = net.manage()
    net.manage(caller=other)
    assert net.wants("hal")["manager"] == "R"  # the nearest one above T
    net.client.post(f"/api/bridge/mandates/{mine['id']}/revoke")
    net.settle()
    assert net.agent(net.R).bridge_targets == [] and net.agent(other).bridge_targets == ["hal"]
    with pytest.raises(ControlDenied, match="bridges.manage"):
        net.open()
    assert net.open(caller=other)["result"] == "open"


def test_the_capability_is_all_it_takes_not_the_preset(net):
    services = net.services
    services.get("skills").seed_builtins()

    def made(preset):
        r = net.client.post(
            f"/api/presets/{preset}/instantiate",
            json={"runtime": "fake", "parent": net.group.id},
        )
        assert r.status_code == 201, r.text
        node = services.graph.get_agent(r.json()["id"])
        net.on_terok(node)
        return node

    worker, operator = made("worker"), made("bridge-operator")
    net.hold(worker, *OPTIONS)
    assert "bridges.manage" in net.call(net.bridge.instructions, net.agent(worker))
    net.manage(caller=worker)
    assert net.agent(worker).bridge_targets == ["hal"]
    assert net.wants("hal")["manager"] == net.agent(worker).name
    assert net.open(caller=worker)["result"] == "open"
    assert net.ask("bridges.usage", {}, worker)["machines"]
    assert net.close(reason="done", caller=worker)["result"] == "closed"

    net.client.patch(f"/api/nodes/{operator.id}", json={"capabilities": []})
    assert "bridges.manage" not in net.call(net.bridge.instructions, net.agent(operator))
    for op, args in (
        ("bridges.list", {}),
        ("bridges.manage", {"machine": "hal", "reason": "x"}),
        ("bridges.open", {"agent": "T", "target": "hal", "reason": "x"}),
        ("bridges.usage", {}),
        ("bridges.close", {"agent": "T", "target": "hal", "reason": "x"}),
    ):
        with pytest.raises(ControlDenied, match=r"needs the capability|bridges\.spawn"):
            net.ask(op, args, operator)


def test_empty_rounds_are_skipped_by_the_timers_own_setting(net):
    from agent_dashboard.messaging.wake import WakeScheduler

    services, now = net.services, [time.time()]
    services.graph.update_agent(
        net.R.id,
        runtime="fake",
        options=AgentOptions(wake_interval_s=60, wake_prompt="round", wake_for_bridges=True),
    )
    net.call(services.sessions.start_agent, net.R.id)
    wake = WakeScheduler(services, clock=lambda: now[0])

    def tick():
        async def run():
            return wake.tick()

        now[0] += 120
        return net.call(run)

    tick()
    assert tick() == []  # nothing open, nothing asked for
    net.client.post(f"/api/agents/{net.T.id}/bridge/hal/open")
    assert tick() == [net.R.id]
    net.client.post(f"/api/agents/{net.T.id}/bridge/hal/close")

    async def idle():
        await await_until(lambda: services.sessions.is_idle(net.R.id))

    net.call(idle)
    assert tick() == []
    # Without the capability the setting means nothing: the timer is an ordinary one.
    services.graph.update_agent(net.R.id, capabilities=[])
    assert tick() == [net.R.id]


def test_on_slurm_its_own_access_starts_no_job(net):
    path = net.gateway.files.directory / "systems" / "hal.toml"
    path.write_text(path.read_text() + '\n[targets.hal.slurm.sbatch]\npartition = "gpu"\n')
    net.call(net.gateway.reload)
    net.bridge._info = None
    net.bridge.registry.set_job_limit("hal", 2)
    net.ask("bridges.manage", {"machine": "hal", "reason": "share"})
    (item,) = net.items()
    assert "2 private jobs" in item.summary
    net.approve(net.requests()[0]["id"])
    net.settle()
    assert net.agent(net.R).bridge_targets == ["hal"]
    assert [c[0] for c in net.gateway.calls if c[0] in ("open", "shared")] == ["open"]
    assert net.gateway.clients_[net.client_of(net.R)]["job_limits"] == {"hal": 0}
    net.open()
    assert net.gateway.clients_[net.client_of(net.T)]["job_limits"] == {"hal": 2}


def test_the_base_alone_asks_every_time(net):
    net.hold(net.R)
    text = net.call(net.bridge.instructions, net.agent(net.R))
    assert "bridges.usage" not in text and "bridges.manage" not in text
    for agent in ("T", "T2"):
        assert net.open(agent)["result"] == "waiting for the user"
    assert len(net.items()) == 2 and net.agent(net.T).bridge_targets == []
    with pytest.raises(ControlDenied, match="only the user grants"):
        net.ask("bridges.manage", {"machine": "hal", "reason": "x"})
    assert not [i for i in net.services.get("attention").list(open_only=True) if i.kind == "option"]
    net.client.post(f"/api/agents/{net.T.id}/bridge/hal/open")
    assert net.close()["targets"]["hal"]["wanted"] is False  # as before: no reason needed


def test_options_are_ticked_and_unticked_at_any_time(net):
    net.hold(net.R, "bridges.manage")
    asked = net.ask("bridges.manage", {"machine": "hal", "reason": "share"})
    (item,) = net.items()
    assert "own access" not in item.summary
    net.approve(asked["request"])
    net.settle()
    net.open()
    assert net.agent(net.R).bridge_targets == []  # no access of its own
    assert "bridges.inspect" not in net.call(net.bridge.instructions, net.agent(net.R))
    net.hold(net.R, *OPTIONS)
    net.settle()
    assert net.agent(net.R).bridge_targets == ["hal"]
    net.hold(net.R, "bridges.manage")
    net.settle()
    assert net.agent(net.R).bridge_targets == [] and net.shown()[0]["state"] == "active"
    net.hold(net.R, "bridges.inspect")  # alone it has no effect
    net.settle()
    assert net.shown()[0]["state"] == "ended" and net.agent(net.R).bridge_targets == []
    assert net.agent(net.T).bridge_targets == ["hal"]
