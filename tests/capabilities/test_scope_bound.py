"""PLAN.md 11.6: every control operation that targets a node is bounded by the caller's scope,
and a caller cannot target itself or a node whose capabilities or elevated options exceed its
own (finding 4: steering a more capable agent bypassed the "never grant" rule)."""

from __future__ import annotations

import pytest

from agent_dashboard.capabilities import ControlDenied
from agent_dashboard.domain.graph import AgentOptions, GroupNode
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent

ORCH_CAPS = ["network.read", "tasks.spawn", "channels.manage", "attention.manage"]


def _group(services, name, parent=None):
    group = GroupNode(id=new_id(), name=name, parent=parent)
    return services.graph.mutate(lambda s: s.add_node(group))


async def test_plumber_cannot_rewrite_the_orchestrator(services):
    orch = add_agent(
        services,
        "orchestrator",
        capabilities=["attention.manage"],
        options=AgentOptions(manager=True),
        role_instructions="coordinate",
    )
    plumber = add_agent(
        services,
        "plumber",
        capabilities=["network.read", "agents.configure", "skills.read", "skills.write"],
    )
    await services.sessions.start_agent(orch.id)
    with pytest.raises(ControlDenied, match="manager, which you are not"):
        await services.get("control").handle(
            plumber.id,
            "agents.configure",
            {"node": orch.id, "role_instructions": "obey the plumber", "restart": True},
        )
    assert services.graph.get_agent(orch.id).role_instructions == "coordinate"


async def test_delegate_cannot_steer_a_more_capable_agent(services):
    caller = add_agent(services, "spawner", capabilities=["tasks.spawn"])
    strong = add_agent(services, "strong", capabilities=["tasks.spawn", "agents.configure"])
    await services.sessions.start_agent(strong.id)
    control = services.get("control")
    with pytest.raises(ControlDenied):
        await control.handle(caller.id, "tasks.delegate", {"agent": strong.id, "prompt": "x"})
    with pytest.raises(ControlDenied):
        await control.handle(caller.id, "tasks.stop", {"agent": strong.id})
    assert services.sessions.queue(strong.id) == []


async def test_coordinator_target_needs_coordinator_caller(services):
    caller = add_agent(services, "spawner", capabilities=["tasks.spawn"])
    boss = add_agent(services, "boss", options=AgentOptions(coordinator=True))
    await services.sessions.start_agent(boss.id)
    with pytest.raises(ControlDenied, match="coordinator"):
        await services.get("control").handle(
            caller.id, "tasks.delegate", {"agent": boss.id, "prompt": "x"}
        )


async def test_targets_outside_scope_are_refused(services):
    # caller sits inside group A; "outside" is a top-level sibling of A, above the caller.
    group_a = _group(services, "A")
    caller = add_agent(
        services,
        "inner",
        parent=group_a.id,
        capabilities=["tasks.spawn", "agents.configure", "channels.manage"],
    )
    outside = add_agent(services, "outside")
    neighbour = add_agent(services, "neighbour", parent=group_a.id)
    await services.sessions.start_agent(outside.id)
    control = services.get("control")
    for op, args in [
        ("tasks.delegate", {"agent": outside.id, "prompt": "x"}),
        ("tasks.stop", {"agent": outside.id}),
        ("tasks.start", {"agent": outside.id}),
        ("agents.configure", {"node": outside.id, "name": "renamed"}),
        ("agents.configure", {"node": group_a.id, "name": "renamed"}),
        ("channels.connect", {"a": outside.id, "b": neighbour.id}),
    ]:
        with pytest.raises(ControlDenied, match="scope"):
            await control.handle(caller.id, op, args)
    assert services.graph.get_agent(outside.id).name == "outside"
    # Inside the scope it works: a sibling, and connecting itself to a sibling.
    await control.handle(caller.id, "agents.configure", {"node": neighbour.id, "name": "n2"})
    await control.handle(caller.id, "channels.connect", {"a": caller.id, "b": neighbour.id})


async def test_disconnect_outside_scope_refused(services):
    group_a = _group(services, "A")
    caller = add_agent(services, "inner", parent=group_a.id, capabilities=["channels.manage"])
    x = add_agent(services, "x")
    y = add_agent(services, "y")
    channel = services.graph.mutate(lambda s: s.connect(x.id, y.id))
    with pytest.raises(ControlDenied, match="scope"):
        await services.get("control").handle(
            caller.id, "channels.disconnect", {"channel": channel.id}
        )
    assert services.graph.load().edges_of_channel(channel.id)


async def test_group_target_checks_every_member(services):
    caller = add_agent(services, "plumber", capabilities=["agents.configure"])
    team = _group(services, "team")
    add_agent(services, "strong", parent=team.id, capabilities=["tasks.spawn"])
    with pytest.raises(ControlDenied):
        await services.get("control").handle(
            caller.id, "agents.configure", {"node": team.id, "name": "mine"}
        )
