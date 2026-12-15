"""Removing a finished task's team (PLAN.md 11.17): the question in the reporting agent's name,
Remove team and Keep, members shared with other items, the changed-team confirmation, and the
question going away by itself."""

from __future__ import annotations

import pytest

from agent_dashboard.board.service import NeedsConfirm
from agent_dashboard.domain.graph import GroupNode
from agent_dashboard.store import new_id
from agent_dashboard.testing import add_agent

OBSERVER = ["tasks.observe", "transcripts.read"]


def group(services, name: str, parent: str | None = None) -> GroupNode:
    node = GroupNode(id=new_id(), name=name, parent=parent)
    return services.graph.mutate(lambda s: s.add_node(node))


def call(services, agent, op: str, args: dict | None = None):
    return services.get("control").handle(agent.id, op, args or {})


def node_ids(services) -> set[str]:
    return set(services.graph.load().nodes)


def open_cleanups(services) -> list:
    return [i for i in services.get("attention").list(open_only=True) if i.kind == "cleanup"]


@pytest.fixture
def team(services):
    """Team: Lead and Worker with a channel between them, a nested group Inner with Deep inside;
    Helper outside the group, in a group Side of its own."""
    board = services.get("board")
    grp = group(services, "Team")
    inner = group(services, "Inner", parent=grp.id)
    side = group(services, "Side")
    lead = add_agent(services, "Lead", parent=grp.id)
    worker = add_agent(services, "Worker", parent=grp.id)
    deep = add_agent(services, "Deep", parent=inner.id)
    helper = add_agent(services, "Helper", parent=side.id)
    channel = services.graph.mutate(lambda s: s.connect(lead.id, worker.id)).id
    item = board.assign(board.create("Port the solver", autostart=False).id, group=grp.id)
    board.patch(item.id, {"agents": [helper.id], "lead_pin": lead.id})
    board.start(item.id)
    return {
        "board": board,
        "item": board.get(item.id),
        "group": grp,
        "inner": inner,
        "side": side,
        "lead": lead,
        "worker": worker,
        "deep": deep,
        "helper": helper,
        "channel": channel,
    }


async def finish(services, t) -> dict:
    return await call(
        services, t["lead"], "board.progress", {"task": t["item"].id, "state": "done"}
    )


async def test_done_by_the_lead_asks_in_its_name(services, team):
    reply = await finish(services, team)
    assert reply["state"] == "review"
    assert "Do not delete agents yourself" in reply["cleanup"]
    [ask] = open_cleanups(services)
    assert ask.agent == team["lead"].id
    assert "'Port the solver' is finished. Remove its team?" in ask.summary
    assert "the group Team with the 3 agents and 1 nested group inside it" in ask.summary
    assert "the agent Helper outside it, with their channels" in ask.summary
    item = team["board"].get(team["item"].id)
    assert item.cleanup is not None and item.cleanup.attention == ask.id
    # Reported again: still one question.
    await finish(services, team)
    assert len(open_cleanups(services)) == 1


async def test_remove_team_deletes_group_agents_channels_and_closes(services, team):
    await finish(services, team)
    view, removed = await team["board"].cleanup(team["item"].id)
    gone = {team[k].id for k in ("group", "inner", "lead", "worker", "deep", "helper", "side")}
    assert gone <= set(removed)
    assert not gone & node_ids(services)
    assert team["channel"] not in services.graph.load().channels
    assert view.state == "done" and view.cleanup is None
    assert open_cleanups(services) == []


async def test_members_of_another_open_item_are_kept(services, team):
    board = team["board"]
    other = board.assign(board.create("Benchmarks", autostart=False).id, group=team["side"].id)
    assert team["helper"].id in {m.id for m in other.members}
    await finish(services, team)
    [ask] = open_cleanups(services)
    assert "Helper" in ask.summary.split("Kept")[1]
    await board.cleanup(team["item"].id)
    left = node_ids(services)
    assert team["helper"].id in left and team["side"].id in left
    assert team["group"].id not in left


async def test_a_kept_member_inside_keeps_the_group(services, team):
    board = team["board"]
    other = board.track(team["inner"].id)  # Deep also works on another open item
    assert other.state != "done"
    await finish(services, team)
    view, removed = await board.cleanup(team["item"].id)
    left = node_ids(services)
    assert {team["deep"].id, team["inner"].id, team["group"].id} <= left
    assert not {team["lead"].id, team["worker"].id, team["helper"].id} & left
    assert team["side"].id not in left  # left empty by the removal


async def test_keep_changes_nothing(services, team):
    await finish(services, team)
    [ask] = open_cleanups(services)
    before = node_ids(services)
    services.get("attention").resolve(ask.id)
    item = team["board"].get(team["item"].id)
    assert item.cleanup is None and item.state == "review"
    assert node_ids(services) == before


async def test_a_changed_team_needs_confirmation(services, team):
    board = team["board"]
    await finish(services, team)
    add_agent(services, "Latecomer", parent=team["group"].id)
    with pytest.raises(NeedsConfirm, match="changed since you were asked.*4 agents"):
        await board.cleanup(team["item"].id)
    assert team["group"].id in node_ids(services)
    await board.cleanup(team["item"].id, confirm=True)
    assert team["group"].id not in node_ids(services)


def test_http_cleanup_and_confirmation(client, services):
    project = client.get("/api/projects").json()[0]["id"]
    item = client.post("/api/board/tasks", json={"title": "Fix it", "project": project}).json()
    agent = client.post(
        "/api/nodes",
        json={"kind": "agent", "name": "W", "runtime": "fake", "parent": item["group"]},
    ).json()
    client.post(f"/api/board/tasks/{item['id']}/joined", json={"agent": agent["id"]})
    # Closing by hand with removal: nobody asked, so the server names what goes first.
    asked = client.post(f"/api/board/tasks/{item['id']}/cleanup", json={})
    assert asked.status_code == 409
    assert asked.json()["detail"]["needs_confirm"]
    assert "the group Fix it with the 1 agent inside it" in asked.json()["detail"]["message"]
    done = client.post(f"/api/board/tasks/{item['id']}/cleanup", json={"confirm": True}).json()
    assert done["task"]["state"] == "done"
    assert {item["group"], agent["id"]} <= set(done["removed"])


async def test_the_question_goes_away_on_reopen_and_delete(services, team):
    board = team["board"]
    await finish(services, team)
    board.reopen(team["item"].id)
    assert open_cleanups(services) == [] and board.get(team["item"].id).cleanup is None
    await finish(services, team)
    assert len(open_cleanups(services)) == 1
    await board.delete(team["item"].id)
    assert open_cleanups(services) == []


async def test_the_question_goes_away_with_the_group(services, team):
    from agent_dashboard.graph.feature import delete_node  # noqa: PLC0415

    await finish(services, team)
    await delete_node(team["group"].id, services)
    assert open_cleanups(services) == []
    assert team["board"].get(team["item"].id).cleanup is None


async def test_closing_by_hand_answers_the_question(services, team):
    await finish(services, team)
    team["board"].close(team["item"].id)
    assert open_cleanups(services) == []


async def test_observer_finishes_an_observed_item_whose_team_is_outside_its_group(services):
    """A reporter may not move agents: the item gets an empty group, the team stays beside it."""
    reporter = add_agent(services, "Reporter", capabilities=OBSERVER)
    b1, b2 = add_agent(services, "B1"), add_agent(services, "B2")
    services.graph.mutate(lambda s: s.connect(b1.id, b2.id))
    raised = await call(
        services,
        reporter,
        "board.raise",
        {"title": "Bench", "goal": "numbers", "agents": ["B1", "B2"]},
    )
    reply = await call(
        services, reporter, "board.progress", {"task": raised["task"], "state": "done"}
    )
    assert "cleanup" in reply
    [ask] = open_cleanups(services)
    assert ask.agent == reporter.id
    assert "the group Bench and the agents B1 and B2 outside it, with their" in ask.summary
    # The reporter is no member: the card still counts the question.
    board = services.get("board")
    assert board.view(board.get(raised["task"])).attention == 1
    await board.cleanup(raised["task"])
    left = node_ids(services)
    assert reporter.id in left and not {b1.id, b2.id} & left
    assert not services.graph.load().channels
