"""Managers and coordinators (PLAN.md 11.6): the authority model as a matrix, plus the limits
that keep it from escalating.

Network (levels in brackets):

    O   orchestrator, manager [0]      T   plain [0]      M0  manager the user made [0]
    G1  group [0]                      G3  group [0]
        C   the caller [1]                 X   plain [1]   (outside C's scope)
        S   plain sibling [1]
        SM  sibling manager [1]
        G2  group [1]
            W   plain [2]
            LM  lower manager [2]

and in a second project (PLAN.md 11.3), never reachable from the first:

    Q   plain [0]      QM  manager [0]      G4  group [0]
                                               QW  plain [1]
"""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.domain.graph import AgentOptions, GroupNode
from agent_dashboard.messaging.models import Refused
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent as _add_agent

CHANGE = ["tasks.spawn", "agents.configure", "agents.delete", "channels.manage"]

# Caller kinds. "plain+caps" holds every changing capability without a role (a plumber-like
# agent); the coordinator holds them too, to show that the role switches them off.
KINDS = {
    "plain": dict(capabilities=[]),
    "plain+caps": dict(capabilities=CHANGE),
    "coordinator": dict(capabilities=CHANGE, options=AgentOptions(coordinator=True)),
    "manager": dict(capabilities=[], options=AgentOptions(manager=True)),
    "orchestrator": None,  # the caller is O itself
}
POSITIONS = [
    "self",
    "sibling",
    "sibling manager",
    "inside a group",
    "lower manager",
    "outside scope",
    "other top-level",
    "other project",
    "inside a group of another project",
]
OPERATIONS = ["message", "configure", "start", "stop", "delete", "connect"]


def add_agent(services, name="agent", parent=None, **fields):
    """Messages reach running agents only: these agents count as running."""
    fields.setdefault("state", "idle")
    return _add_agent(services, name, parent, **fields)


def _group(services, name, parent=None):
    group = GroupNode(id=new_id(), name=name, parent=parent)
    return services.graph.mutate(lambda s: s.add_node(group))


def build(services, kind: str) -> dict:
    manager = AgentOptions(manager=True)
    n = {}
    n["O"] = add_agent(services, "O", capabilities=["attention.manage"], options=manager)
    n["T"] = add_agent(services, "T")
    n["M0"] = add_agent(services, "M0", options=manager)
    g1, g3 = _group(services, "G1"), _group(services, "G3")
    n["X"] = add_agent(services, "X", parent=g3.id)
    if KINDS[kind] is not None:
        n["C"] = add_agent(services, "C", parent=g1.id, **KINDS[kind])
    n["S"] = add_agent(services, "S", parent=g1.id)
    n["SM"] = add_agent(services, "SM", parent=g1.id, options=manager)
    g2 = _group(services, "G2", parent=g1.id)
    n["W"] = add_agent(services, "W", parent=g2.id)
    n["LM"] = add_agent(services, "LM", parent=g2.id, options=manager)
    n["G1"], n["G2"], n["G3"] = g1, g2, g3
    other = services.projects.create("second")
    n["Q"] = add_agent(services, "Q", project=other.id)
    n["QM"] = add_agent(services, "QM", project=other.id, options=manager)
    g4 = GroupNode(id=new_id(), name="G4", project=other.id)
    services.graph.mutate(lambda s: s.add_node(g4))
    n["QW"] = add_agent(services, "QW", parent=g4.id)
    n["G4"] = g4
    return n


def caller_and_target(n: dict, kind: str, position: str):
    if kind == "orchestrator":
        caller = n["O"]
        target = {
            "self": "O",
            "sibling": "T",
            "sibling manager": "M0",
            "inside a group": "W",
            "lower manager": "SM",
            "outside scope": None,  # a level 0 manager has nothing outside its scope
            "other top-level": "T",
            "other project": "Q",
            "inside a group of another project": "QW",
        }[position]
    else:
        caller = n["C"]
        target = {
            "self": "C",
            "sibling": "S",
            "sibling manager": "SM",
            "inside a group": "W",
            "lower manager": "LM",
            "outside scope": "X",
            "other top-level": "T",
            "other project": "Q",
            "inside a group of another project": "QW",
        }[position]
    return caller, (n[target] if target else None)


def expected(kind: str, position: str, op: str) -> bool:
    if "project" in position:
        return False  # scopes, control operations and messages never leave the project
    reach = {"sibling", "sibling manager", "inside a group", "lower manager"}
    if kind == "orchestrator":
        reach.add("other top-level")  # its siblings are the other top-level nodes
    if op == "message":
        return kind in ("coordinator", "manager", "orchestrator") and position in reach
    if kind in ("plain", "coordinator"):
        return False
    if kind == "plain+caps":  # capabilities bounded by scope, never a higher role
        return position in {"sibling", "inside a group"}
    return position in reach - {"sibling manager"}


async def attempt(services, caller, target, op: str) -> bool:
    control = services.get("control")
    try:
        if op == "message":
            services.get("messaging").send(caller.id, target.id, "hello")
        elif op == "configure":
            await control.handle(caller.id, "agents.configure", {"node": target.id, "name": "x2"})
        elif op == "start":
            await control.handle(caller.id, "tasks.start", {"agent": target.id})
        elif op == "stop":
            await control.handle(caller.id, "tasks.stop", {"agent": target.id})
        elif op == "delete":
            await control.handle(caller.id, "agents.delete", {"node": target.id})
        elif op == "connect":
            await control.handle(caller.id, "channels.connect", {"a": target.id, "b": caller.id})
    except (ControlDenied, ControlError, Refused):
        return False
    return True


@pytest.mark.parametrize("op", OPERATIONS)
@pytest.mark.parametrize("position", POSITIONS)
@pytest.mark.parametrize("kind", list(KINDS))
async def test_authority_matrix(services, kind, position, op):
    n = build(services, kind)
    caller, target = caller_and_target(n, kind, position)
    if target is None:
        pytest.skip("nothing is outside the scope of a level 0 node")
    if op == "connect" and target.id == caller.id:
        pytest.skip("connecting a node to itself is not a channel")
    ok = await attempt(services, caller, target, op)
    assert ok == expected(kind, position, op), (kind, position, op)
    if op == "delete":
        assert (target.id in services.graph.load().nodes) != ok


# ------------------------------------------------------------------ granting roles


async def test_manager_makes_managers_only_below_its_level(services):
    n = build(services, "manager")
    control = services.get("control")
    # S is beside C (level 1, like C): refused. W is inside G2 (level 2): allowed.
    with pytest.raises(ControlDenied, match="only below your level"):
        await control.handle(
            n["C"].id, "agents.configure", {"node": n["S"].id, "options": {"manager": True}}
        )
    await control.handle(
        n["C"].id, "agents.configure", {"node": n["W"].id, "options": {"manager": True}}
    )
    assert services.graph.get_agent(n["W"].id).options.manager
    # Coordinators are below managers: a manager may make one at its own level.
    await control.handle(
        n["C"].id, "agents.configure", {"node": n["S"].id, "options": {"coordinator": True}}
    )
    assert services.graph.get_agent(n["S"].id).options.coordinator


async def test_spawning_a_manager_needs_a_group_below(services):
    services.get("skills").seed_builtins()
    n = build(services, "manager")
    control = services.get("control")
    with pytest.raises(ControlDenied, match="only below your level"):
        await control.handle(n["C"].id, "tasks.spawn", {"preset": "manager", "start": False})
    result = await control.handle(
        n["C"].id, "tasks.spawn", {"preset": "manager", "parent": "G2", "start": False}
    )
    spawned = services.graph.get_agent(result["agent"])
    assert spawned.options.manager and spawned.parent == n["G2"].id


async def test_only_the_user_makes_level_0_managers(services):
    n = build(services, "orchestrator")
    control = services.get("control")
    with pytest.raises(ControlDenied, match="Only the user"):
        await control.handle(
            n["O"].id, "agents.configure", {"node": n["T"].id, "options": {"manager": True}}
        )
    with pytest.raises(ControlDenied, match="Only the user"):
        await control.handle(n["O"].id, "tasks.spawn", {"preset": "manager", "start": False})
    assert not services.graph.get_agent(n["T"].id).options.manager


def test_the_user_may_always_set_roles(client):
    top = client.post("/api/nodes", json={"kind": "agent", "name": "top", "runtime": "fake"})
    node = top.json()
    patched = client.patch(f"/api/nodes/{node['id']}", json={"options": {"manager": True}})
    assert patched.status_code == 200 and patched.json()["options"]["manager"] is True


async def test_plain_and_coordinator_cannot_hand_out_roles(services):
    n = build(services, "plain+caps")
    control = services.get("control")
    for option in ("coordinator", "manager"):
        with pytest.raises(ControlDenied, match=option):
            await control.handle(
                n["C"].id, "agents.configure", {"node": n["S"].id, "options": {option: True}}
            )


async def test_manager_cannot_grant_a_capability_it_lacks(services):
    n = build(services, "manager")
    with pytest.raises(ControlDenied, match="skills.write"):
        await services.get("control").handle(
            n["C"].id,
            "agents.configure",
            {"node": n["S"].id, "capabilities": ["skills.write"]},
        )
    # What the role brings may be handed on.
    await services.get("control").handle(
        n["C"].id, "agents.configure", {"node": n["S"].id, "capabilities": ["agents.delete"]}
    )


async def test_orchestrator_creates_any_role_but_a_level_0_manager(services):
    services.get("skills").seed_builtins()
    n = build(services, "orchestrator")
    control = services.get("control")
    for preset in ("skill-manager", "plumber", "reporter", "repo-controller"):
        result = await control.handle(n["O"].id, "tasks.spawn", {"preset": preset, "start": False})
        # It manages what it made, though the agent holds capabilities it does not.
        await control.handle(n["O"].id, "agents.delete", {"node": result["agent"]})
    await control.handle(
        n["O"].id, "agents.configure", {"node": n["T"].id, "capabilities": ["skills.write"]}
    )
    # It hands them out but leaves their work to the roles it creates.
    with pytest.raises(ControlDenied):
        await control.handle(n["O"].id, "skills.list", {})
    # A manager inside a group still holds only what its role brings.
    with pytest.raises(ControlDenied, match="skills.write"):
        await control.handle(
            n["SM"].id, "agents.configure", {"node": n["W"].id, "capabilities": ["skills.write"]}
        )
    with pytest.raises(ControlDenied, match="Only the user"):
        await control.handle(n["O"].id, "tasks.spawn", {"preset": "orchestrator", "start": False})


class FakeBridge:
    def __init__(self):
        self.calls = []

    async def close(self, agent_id, target):
        self.calls.append(("close", agent_id, target))
        return self._status(agent_id, target, False)

    def _status(self, agent_id, target, wanted):
        from agent_dashboard.bridge.models import AgentBridge, TargetState

        return AgentBridge(
            agent=agent_id, status="ok", targets=[TargetState(name=target, wanted=wanted)]
        )


async def test_only_the_orchestrator_closes_bridges_and_opening_needs_bridges_spawn(services):
    n = build(services, "manager")
    bridge = FakeBridge()
    services.extras["bridge"] = bridge
    control = services.get("control")
    done = await control.handle(n["O"].id, "bridges.close", {"agent": "W", "target": "hal"})
    assert not done["targets"]["hal"]["wanted"]
    await control.handle(n["O"].id, "bridges.close", {"agent": n["O"].id, "target": "rosi"})
    assert len(bridge.calls) == 2
    with pytest.raises(ControlDenied, match="orchestrator"):
        await control.handle(n["C"].id, "bridges.close", {"agent": "S", "target": "hal"})
    with pytest.raises(ControlDenied, match="manager at your own level"):
        await control.handle(n["O"].id, "bridges.close", {"agent": "M0", "target": "hal"})
    with pytest.raises(ControlError):
        await control.handle(n["O"].id, "bridges.close", {"agent": "Q", "target": "hal"})
    # Asking the host to open one needs bridges.spawn, which only the user grants.
    with pytest.raises(ControlDenied, match="bridges.spawn"):
        await control.handle(
            n["O"].id, "bridges.open", {"agent": "W", "target": "hal", "reason": "x"}
        )


async def test_manager_cannot_touch_a_node_holding_more(services):
    n = build(services, "manager")
    services.graph.update_agent(n["W"].id, capabilities=["transcripts.read"])
    with pytest.raises(ControlDenied, match="transcripts.read"):
        await services.get("control").handle(n["C"].id, "agents.delete", {"node": n["G2"].id})
    assert n["G2"].id in services.graph.load().nodes


async def test_manager_cannot_delete_its_own_group(services):
    n = build(services, "manager")
    services.graph.mutate(lambda s: s.move(n["C"].id, n["G2"].id))
    with pytest.raises(ControlDenied):
        await services.get("control").handle(n["C"].id, "agents.delete", {"node": "G2"})


# ------------------------------------------------------------------ coordinators


async def test_coordinator_cannot_change_anything_even_with_capabilities(services):
    services.get("skills").seed_builtins()
    n = build(services, "coordinator")
    services.graph.update_agent(n["C"].id, capabilities=[*CHANGE, "skills.write", "network.read"])
    control = services.get("control")
    calls = [
        ("tasks.spawn", {"preset": "worker", "start": False}),
        ("groups.create", {"name": "new"}),
        ("agents.configure", {"node": n["S"].id, "name": "s2"}),
        ("agents.delete", {"node": n["S"].id}),
        ("tasks.stop", {"agent": n["S"].id}),
        ("channels.connect", {"a": n["S"].id, "b": n["W"].id}),
    ]
    for op, args in calls:
        with pytest.raises(ControlDenied, match="coordinator"):
            await control.handle(n["C"].id, op, args)
    # Reading still works, and so does messaging across the scope.
    await control.handle(n["C"].id, "network.read", {})
    services.get("messaging").send(n["C"].id, "G2", "status please", to_all=True)
    listed = await control.handle(n["C"].id, "control.list", {})
    assert listed["role"] == "coordinator"
    assert "tasks.spawn" not in listed["capabilities"]
    # Skill upkeep is not a network change: a coordinator granted skills.write keeps it.
    assert "skills.write" in listed["capabilities"]


# ------------------------------------------------------------------ groups.create, role skills


async def test_manager_creates_a_group_and_staffs_it(services):
    n = build(services, "manager")
    control = services.get("control")
    made = await control.handle(
        n["C"].id, "groups.create", {"name": "Docs", "members": [n["S"].id]}
    )
    state = services.graph.load()
    assert state.nodes[made["group"]].parent == n["G1"].id
    assert state.nodes[n["S"].id].parent == made["group"]
    with pytest.raises(ControlDenied, match="manager at your own level"):
        await control.handle(n["C"].id, "groups.create", {"name": "Q", "members": [n["SM"].id]})


async def test_top_level_group_belongs_to_the_callers_project(services):
    other = services.projects.create("trading")
    orchestrator = add_agent(services, "O", project=other.id, options=AgentOptions(manager=True))
    worker = add_agent(services, "W", project=other.id)
    control = services.get("control")
    made = await control.handle(
        orchestrator.id, "groups.create", {"name": "Research", "members": [worker.id]}
    )
    state = services.graph.load()
    assert state.nodes[made["group"]].project == other.id
    assert state.nodes[worker.id].parent == made["group"]
    listed = await control.handle(orchestrator.id, "network.read", {})
    assert made["group"] in {node["id"] for node in listed["nodes"]}
    spawned = await control.handle(
        orchestrator.id,
        "tasks.spawn",
        {"preset": "worker", "parent": made["group"], "start": False},
    )
    assert services.graph.get_agent(spawned["agent"]).parent == made["group"]
    await control.handle(orchestrator.id, "agents.delete", {"node": made["group"]})


async def test_role_skill_comes_and_goes_with_the_option(services):
    skills = services.get("skills")
    skills.seed_builtins()
    agent = add_agent(services, "a")

    def names() -> dict[str, list[str]]:
        return {e.name: [s.name for s in e.sources] for e in skills.effective(agent.id)}

    assert "network-management" not in names() and "network-coordination" not in names()
    services.graph.update_agent(agent.id, options=AgentOptions(coordinator=True))
    assert names()["network-coordination"] == ["coordinator role"]
    services.graph.update_agent(agent.id, options=AgentOptions(manager=True))
    assert names()["network-management"] == ["manager role"]
    assert "network-coordination" not in names()
    services.graph.update_agent(agent.id, options=AgentOptions())
    assert "network-management" not in names()


def test_stored_super_mode_migrates_to_coordinator(services):
    agent = add_agent(services, "old")
    services.store.execute(
        "UPDATE nodes SET data=json_set(data, '$.options', json(?)) WHERE id=?",
        ['{"wake_interval_s": 0, "wake_prompt": "", "super_mode": true}', agent.id],
    )
    loaded = services.graph.get_agent(agent.id)
    assert loaded.options.coordinator and not loaded.options.manager


# ------------------------------------------------------------------ broadcast


BROADCAST_REACH = {
    "plain": None,  # refused
    "plain+caps": None,
    "coordinator": {"S", "SM", "W", "LM"},
    "manager": {"S", "SM", "W", "LM"},
    "orchestrator": {"T", "M0", "X", "S", "SM", "W", "LM"},
}


@pytest.mark.parametrize("kind", list(KINDS))
async def test_broadcast_reaches_exactly_the_scope(services, kind):
    n = build(services, kind)
    caller = n["O"] if kind == "orchestrator" else n["C"]
    router = services.get("messaging")
    want = BROADCAST_REACH[kind]
    if want is None:
        with pytest.raises(Refused, match="messages.scope"):
            router.broadcast(caller.id, "hello all")
        return
    message = router.broadcast(caller.id, "hello all")
    assert message.broadcast and message.channel is None
    assert set(message.recipients) == {n[name].id for name in want}
    # One stored message, not one per recipient.
    assert len(router.messages(agent=caller.id)) == 1


async def test_broadcast_to_a_group_inside_the_scope_only(services):
    n = build(services, "coordinator")
    router = services.get("messaging")
    message = router.broadcast(n["C"].id, "G2 only", group="G2")
    assert set(message.recipients) == {n["W"].id, n["LM"].id}
    with pytest.raises(Refused, match="outside your scope"):
        router.broadcast(n["C"].id, "not mine", group="G3")


async def test_broadcast_answers_reach_the_sender_only(services):
    n = build(services, "manager")
    router = services.get("messaging")
    message = router.broadcast(n["C"].id, "who has the cluster?")
    answer = router.send(n["W"].id, "C", "I do", reply_to=message.id)
    assert answer.recipients == [n["C"].id] and answer.channel is None
    with pytest.raises(Refused, match="sender only"):
        router.send(n["W"].id, "S", "psst", reply_to=message.id)
    # Someone who did not receive it gets no shortcut to the sender.
    with pytest.raises(Refused):
        router.send(n["X"].id, "C", "me too", reply_to=message.id)


async def test_broadcast_budget_and_no_loop_brake(services):
    n = build(services, "coordinator")
    router = services.get("messaging")
    for i in range(3):
        router.broadcast(n["C"].id, f"note {i}")
    with pytest.raises(Refused, match="broadcast budget"):
        router.broadcast(n["C"].id, "one too many")
    assert not router._pairs and not router._sends.get(n["C"].id)
    # Ordinary messages keep their own budget.
    router.send(n["C"].id, "S", "still fine")


async def test_broadcast_skill_comes_with_either_role(services):
    skills = services.get("skills")
    skills.seed_builtins()
    for options in (AgentOptions(coordinator=True), AgentOptions(manager=True)):
        agent = add_agent(services, f"a{options.role}", options=options)
        names = {e.name: e.sources[0].name for e in skills.effective(agent.id)}
        assert names["network-broadcast"] == f"{options.role} role"
    plain = add_agent(services, "plain")
    assert "network-broadcast" not in {e.name for e in skills.effective(plain.id)}


# ------------------------------------------------------------------ projects (PLAN.md 11.3)


async def test_broadcast_and_network_read_stay_in_the_project(services):
    n = build(services, "orchestrator")
    services.graph.update_agent(n["O"].id, options=AgentOptions(manager=True, cross_project=True))
    message = services.get("messaging").broadcast(n["O"].id, "all hands")
    assert n["Q"].id not in message.recipients and n["QW"].id not in message.recipients
    assert message.project == n["O"].project
    seen = await services.get("control").handle(n["O"].id, "network.read", {})
    names = {node["name"] for node in seen["nodes"]}
    assert "Q" not in names and "QW" not in names and "T" in names
    for name in ("Q", "QM", "QW"):
        with pytest.raises(ControlError, match="no agent"):
            await services.get("control").handle(n["O"].id, "tasks.stop", {"agent": name})


async def test_cross_project_reach_messages_only(services):
    """With options.cross_project a level 0 agent may open a channel into another project
    (as a level 0 coordinator there); it still manages nothing there."""
    n = build(services, "orchestrator")
    router = services.get("messaging")
    with pytest.raises(Refused):
        router.send(n["O"].id, n["QW"].id, "hello")
    services.graph.update_agent(n["O"].id, options=AgentOptions(manager=True, cross_project=True))
    message = router.send(n["O"].id, "second/QW", "hello")
    assert message.recipients == [n["QW"].id]
    channel = services.graph.load().channels[message.channel]
    assert channel.kind == "dynamic" and channel.project == n["O"].project
    assert channel.peer_project == n["Q"].project
    # The other project's dashboard shows it, with the opener as a border marker.
    network = services.graph.network(n["Q"].project, services.projects.names())
    assert channel.id in {c.id for c in network.channels}
    assert [f.name for f in network.foreign] == ["O"]
    # The recipient may answer over that channel.
    assert router.send(n["QW"].id, "O", "hi back").recipients == [n["O"].id]
    control = services.get("control")
    with pytest.raises(ControlError):
        await control.handle(n["O"].id, "agents.configure", {"node": n["QW"].id, "name": "x"})
    with pytest.raises(ControlError):
        await control.handle(n["O"].id, "channels.connect", {"a": n["O"].id, "b": n["Q"].id})


async def test_cross_project_is_level_0_only_and_not_granted_freely(services):
    n = build(services, "manager")
    services.graph.update_agent(n["C"].id, options=AgentOptions(manager=True, cross_project=True))
    with pytest.raises(Refused):  # C is at level 1: the option gives it nothing
        services.get("messaging").send(n["C"].id, n["Q"].id, "hello")
    control = services.get("control")
    o = n["O"]
    with pytest.raises(ControlDenied, match="has it itself"):
        await control.handle(
            o.id, "agents.configure", {"node": n["T"].id, "options": {"cross_project": True}}
        )
    services.graph.update_agent(o.id, options=AgentOptions(manager=True, cross_project=True))
    await control.handle(
        o.id, "agents.configure", {"node": n["T"].id, "options": {"cross_project": True}}
    )
    assert services.graph.get_agent(n["T"].id).options.cross_project


async def test_managers_and_coordinators_restart_agents_in_scope(services):
    from agent_dashboard.capabilities.operations import OPERATIONS

    control = services.get("control")
    for role in ("coordinator", "manager"):
        n = build(services, role)
        target = n["S"]
        result = await control.handle(n["C"].id, "tasks.restart", {"agent": target.id})
        assert result["state"] == "starting"
        services.graph.set_agent_state(target.id, "working")
        with pytest.raises(ControlError, match="force"):
            await control.handle(n["C"].id, "tasks.restart", {"agent": target.id})
        with pytest.raises(ControlDenied):
            await control.handle(n["C"].id, "tasks.restart", {"agent": n["C"].id})
    plain = add_agent(services, "plain")
    with pytest.raises(ControlDenied, match="managers and coordinators"):
        await control.handle(plain.id, "tasks.restart", {"agent": "x"})
    assert OPERATIONS["tasks.restart"].available is not None


async def test_messages_scope_gives_a_plain_agent_the_reach_and_nothing_else(services):
    n = build(services, "plain")
    caller = services.graph.update_agent(n["C"].id, capabilities=["messages.scope"])
    router, control = services.get("messaging"), services.get("control")
    message = router.broadcast(caller.id, "hello all")
    assert set(message.recipients) == {n[name].id for name in BROADCAST_REACH["coordinator"]}
    assert {s["name"] for s in router.state_document(caller, services.graph.load())["scope"]}
    names = {e.name: e.sources[0].name for e in services.get("skills").effective(caller.id)}
    assert names["network-broadcast"] == names["network-coordination"] == "messages.scope"
    # Restarting and making coordinators stay with the roles.
    with pytest.raises(ControlDenied, match="managers and coordinators"):
        await control.handle(caller.id, "tasks.restart", {"agent": n["W"].id})
    services.graph.update_agent(caller.id, capabilities=["messages.scope", "agents.configure"])
    with pytest.raises(ControlDenied, match="coordinator"):
        await control.handle(
            caller.id, "agents.configure", {"node": n["S"].id, "options": {"coordinator": True}}
        )


async def test_messages_scope_is_passed_on_only_by_who_holds_it(services):
    n = build(services, "plain")
    grant = {"node": n["S"].id, "capabilities": ["messages.scope"]}
    services.graph.update_agent(n["C"].id, capabilities=["agents.configure"])
    with pytest.raises(ControlDenied, match="messages.scope"):
        await services.get("control").handle(n["C"].id, "agents.configure", grant)
    services.graph.update_agent(n["C"].id, options=AgentOptions(manager=True))
    await services.get("control").handle(n["C"].id, "agents.configure", grant)
    assert services.graph.get_agent(n["S"].id).capabilities == ["messages.scope"]
