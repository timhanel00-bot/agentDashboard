"""Finding 9 (reviewer's repro): opening a channel to a group after one to a member reached
only the member, because the member's channel was handed back for the group."""

from agent_dashboard.domain.graph import AgentOptions, GroupNode
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent


async def test_open_group_after_member(services):
    boss = add_agent(services, "boss", options=AgentOptions(coordinator=True))
    grp = GroupNode(id=new_id(), name="team")
    services.graph.mutate(lambda s: s.add_node(grp))
    x = add_agent(services, "x", parent=grp.id, state="idle")
    y = add_agent(services, "y", parent=grp.id, state="idle")
    router = services.get("messaging")
    c1 = router.open_channel(boss.id, "x")
    c2 = router.open_channel(boss.id, "team")
    assert c1.id != c2.id
    assert router.open_channel(boss.id, "team").id == c2.id  # reused when it fits
    assert router.open_channel(boss.id, "x").id == c1.id
    m = router.send(boss.id, "team", "hello team", to_all=True)
    assert set(m.recipients) == {x.id, y.id}
