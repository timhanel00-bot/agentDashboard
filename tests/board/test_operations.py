"""The board.* control operations: who may call them, scope, limits and the user's text."""

from __future__ import annotations

import pytest

from agent_dashboard.board import operations
from agent_dashboard.capabilities import ControlDenied, ControlError
from agent_dashboard.capabilities.registry import effective_capabilities
from agent_dashboard.domain.graph import GroupNode
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent

OBSERVER = ["tasks.observe", "transcripts.read"]


def group(services, name: str, parent: str | None = None) -> GroupNode:
    node = GroupNode(id=new_id(), name=name, parent=parent)
    return services.graph.mutate(lambda s: s.add_node(node))


@pytest.fixture
def net(services):
    """A reporter at the top level beside two teams; a third team sits inside team A."""
    a, b = group(services, "Team A"), group(services, "Team B")
    inner = group(services, "Inner", parent=a.id)
    return {
        "reporter": add_agent(services, "Reporter", capabilities=OBSERVER),
        "a1": add_agent(services, "A1", parent=a.id),
        "a2": add_agent(services, "A2", parent=a.id),
        "b1": add_agent(services, "B1", parent=b.id),
        "inner": add_agent(services, "Deep", parent=inner.id),
        "a": a,
        "b": b,
    }


def call(services, agent, op: str, args: dict | None = None):
    return services.get("control").handle(agent.id, op, args or {})


async def test_observe_needs_transcripts_read(services):
    lone = add_agent(services, "Lone", capabilities=["tasks.observe"])
    assert "tasks.observe" not in effective_capabilities(lone)
    with pytest.raises(ControlDenied, match="together with transcripts.read"):
        await call(services, lone, "board.list")


async def test_raise_list_and_duplicates(services, net):
    reporter = net["reporter"]
    raised = await call(
        services,
        reporter,
        "board.raise",
        {"title": "Port the solver", "goal": "Run it on GPUs", "agents": ["A1", "A2"]},
    )
    item = services.get("board").get(raised["task"])
    assert (item.origin, item.state, item.created_by) == ("observed", "running", reporter.id)
    listed = (await call(services, reporter, "board.list"))["tasks"]
    assert [t["title"] for t in listed] == ["Port the solver"]
    assert listed[0]["members"] == ["A1", "A2"] and not listed[0]["no_description"]
    with pytest.raises(ControlError, match="same title"):
        await call(
            services,
            reporter,
            "board.raise",
            {"title": "port the SOLVER", "goal": "again", "agents": ["B1"]},
        )
    with pytest.raises(ControlError, match="same agents"):
        await call(
            services,
            reporter,
            "board.raise",
            {"title": "Other name", "goal": "again", "agents": ["A2", "A1"]},
        )
    # Agents outside the caller's scope are refused.
    a1 = net["a1"]
    services.graph.update_agent(a1.id, capabilities=OBSERVER)
    with pytest.raises(ControlDenied, match="outside your scope"):
        await call(
            services, a1, "board.raise", {"title": "Mine", "goal": "x" * 5, "agents": ["B1"]}
        )


async def test_raise_limits(services, net, monkeypatch):
    reporter = net["reporter"]
    for n in range(operations.RAISES_PER_HOUR):
        agents = [["A1"], ["A2"], ["B1"], ["Deep"], ["A1", "B1"], ["A2", "B1"]][n]
        await call(
            services,
            reporter,
            "board.raise",
            {"title": f"Goal {n}", "goal": "something", "agents": agents},
        )
    with pytest.raises(ControlError, match="within the last hour"):
        await call(
            services,
            reporter,
            "board.raise",
            {"title": "Seven", "goal": "x" * 5, "agents": ["Deep", "A1"]},
        )
    monkeypatch.setattr(operations, "MAX_OBSERVED", 6)
    services.get("board")._raised.clear()
    with pytest.raises(ControlError, match="6 open observed items"):
        await call(
            services,
            reporter,
            "board.raise",
            {"title": "Eight", "goal": "x" * 5, "agents": ["Deep", "A2"]},
        )


async def test_describe_never_overwrites_the_user(services, net):
    board = services.get("board")
    reporter = net["reporter"]
    tracked = board.track(net["a"].id)
    result = await call(
        services,
        reporter,
        "board.describe",
        {"task": tracked.id, "description": "Builds the GPU port", "title": "GPU port"},
    )
    item = board.get(tracked.id)
    assert item.description == "Builds the GPU port" and result["changed"] == ["description"]
    assert item.title == "Team A" and result["kept"] == ["title"]  # the group's name, the user's
    # Now it has a description: describe is for observed items and empty ones.
    with pytest.raises(ControlError, match="has a description"):
        await call(services, reporter, "board.describe", {"task": tracked.id, "description": "new"})
    raised = await call(
        services, reporter, "board.raise", {"title": "Bench", "goal": "numbers", "agents": ["B1"]}
    )
    board.patch(raised["task"], {"description": "The user's words", "difficulty": 2})
    result = await call(
        services,
        reporter,
        "board.describe",
        {"task": raised["task"], "description": "Mine", "difficulty": 5, "agents": ["B1", "A1"]},
    )
    item = board.get(raised["task"])
    assert item.description == "The user's words" and item.difficulty == 2
    assert set(result["kept"]) == {"description", "difficulty"} and item.agents == [
        net["b1"].id,
        net["a1"].id,
    ]


async def test_progress_permissions_and_limits(services, net):
    board = services.get("board")
    project = services.projects.default_id()
    item = board.assign(board.create("Speed up", autostart=False).id, group=net["a"].id)
    assert item.project == project
    board.start(item.id)
    lead = services.graph.get_agent(board.get(item.id).lead)
    other = net["a2"] if lead.id == net["a1"].id else net["a1"]
    control = services.get("control")
    # control.list offers board.progress to the lead and to observers only.
    for agent, offered in ((lead, True), (other, False), (net["reporter"], True)):
        names = {
            o["operation"]
            for o in (await control.handle(agent.id, "control.list", {}))["operations"]
        }
        assert ("board.progress" in names) is offered
    with pytest.raises(ControlDenied, match="tell your lead"):
        await call(services, other, "board.progress", {"task": item.id, "percent": 10})
    await call(
        services, lead, "board.progress", {"task": item.id, "milestone": "Builds", "percent": 30}
    )
    with pytest.raises(ControlError, match="only bigger steps"):
        await call(services, lead, "board.progress", {"task": item.id, "milestone": "Typo fixed"})
    with pytest.raises(ControlError, match="milestone"):
        await call(services, lead, "board.progress", {"task": item.id, "milestone": "x" * 281})
    # Observers note milestones but do not finish the lead's item.
    reporter = net["reporter"]
    await call(services, reporter, "board.progress", {"task": item.id, "milestone": "Tests pass"})
    with pytest.raises(ControlDenied, match="only the item's lead"):
        await call(services, reporter, "board.progress", {"task": item.id, "state": "done"})
    board.clock = lambda: 10**12  # ten minutes later, and more
    await call(
        services,
        lead,
        "board.progress",
        {"task": item.id, "milestone": "Faster by 2x", "difficulty": 3},
    )
    done = await call(services, lead, "board.progress", {"task": item.id, "state": "done"})
    assert done["state"] == "review"
    item = board.get(item.id)
    assert [m.text for m in item.milestones] == ["Builds", "Tests pass", "Faster by 2x"]
    assert (item.progress, item.difficulty, item.difficulty_by) == (30, 3, lead.id)
    # Out of scope for an observer inside another team.
    b1 = net["b1"]
    services.graph.update_agent(b1.id, capabilities=OBSERVER)
    with pytest.raises(ControlError, match="no task item"):
        await call(services, b1, "board.progress", {"task": item.id, "milestone": "seen"})


async def test_observer_finishes_an_observed_item(services, net):
    reporter = net["reporter"]
    raised = await call(
        services, reporter, "board.raise", {"title": "Bench", "goal": "numbers", "agents": ["B1"]}
    )
    await call(services, reporter, "board.progress", {"task": raised["task"], "state": "done"})
    assert services.get("board").get(raised["task"]).state == "review"


async def test_milestones_keep_the_last_twenty(services, net):
    board = services.get("board")
    item = board.track(net["b"].id)
    item = board.get(item.id)
    for n in range(25):
        board.note_progress(item, "user", f"step {n}", None)
    assert len(item.milestones) == 20 and item.milestones[0].text == "step 5"


MANAGER = [*OBSERVER, "tasks.spawn"]


async def test_raise_gives_the_item_a_group(services, net):
    """A caller that manages its siblings gets a new group named after the item with them
    inside; agents elsewhere stay where they are and count from outside."""
    boss = add_agent(services, "Boss", capabilities=MANAGER, preset="orchestrator")
    small = add_agent(services, "Worker (Small)", preset="worker")
    mesh = add_agent(services, "Mesh walk", preset="worker")
    raised = await call(
        services,
        boss,
        "board.raise",
        {"title": "Grid error message", "goal": "Name the limit", "agents": [small.id, "A1"]},
    )
    state = services.graph.load()
    item = services.get("board").get(raised["task"])
    group = state.nodes[item.group]
    assert raised["group"] == {
        "id": group.id,
        "name": "Grid error message",
        "created": True,
        "moved": ["Worker (Small)"],
    }
    assert isinstance(group, GroupNode) and group.parent is None and item.created_group
    assert state.nodes[small.id].parent == group.id
    assert state.nodes[net["a1"].id].parent == net["a"].id  # beside nothing it may move
    assert raised["rename"] == ["Worker (Small)"] and "agents.configure" in raised["note"]
    # A group holding exactly the team is adopted; one that holds more is not.
    team = group_of(services, "Bench team", [mesh.id])
    again = await call(
        services, boss, "board.raise", {"title": "Bench", "goal": "numbers", "agents": [mesh.id]}
    )
    assert again["group"]["id"] == team and not again["group"]["created"]
    assert "rename" not in again
    wider = await call(
        services, boss, "board.raise", {"title": "Port", "goal": "to GPUs", "agents": ["A1"]}
    )
    assert wider["group"]["created"] and wider["group"]["id"] != net["a"].id
    # A named group that already carries an item is refused.
    with pytest.raises(ControlError, match="already carries"):
        await call(
            services,
            boss,
            "board.raise",
            {"title": "Other", "goal": "x" * 5, "agents": ["B1"], "group": "Bench team"},
        )


def group_of(services, name: str, members: list[str]) -> str:
    node = group(services, name)
    services.graph.mutate(lambda s: [s.move(m, node.id, s.free_slot(node.id)) for m in members])
    return node.id


async def test_group_puts_an_old_item_into_a_group(services, net):
    board = services.get("board")
    boss = add_agent(services, "Boss", capabilities=MANAGER)
    worker = add_agent(services, "Solver port")
    raised = await call(
        services, boss, "board.raise", {"title": "Old", "goal": "from before", "agents": ["B1"]}
    )
    item = board.get(raised["task"])
    item.group, item.created_group = None, False  # as items raised before groups were needed
    board.save(item)
    item.agents.append(worker.id)
    board.save(item)
    placed = await call(services, boss, "board.group", {"task": item.id})
    assert placed["group"]["moved"] == ["Solver port"]
    assert board.get(item.id).group == placed["group"]["id"]
    with pytest.raises(ControlError, match="already lives in group"):
        await call(services, boss, "board.group", {"task": item.id})
