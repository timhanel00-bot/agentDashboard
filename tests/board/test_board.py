"""The Tasks board (PLAN.md 11.17): lifecycle, lead and handover, the agent limit, group
deletion, the token estimate, backups and the HTTP API, on the fake runtime."""

from __future__ import annotations

import pytest

from agent_dashboard.board.brief import pick_lead
from agent_dashboard.board.service import LEADS, BoardConflict, group_name
from agent_dashboard.board.tokens import TokenEstimate
from agent_dashboard.capabilities import ControlError
from agent_dashboard.domain.graph import AgentNode, AgentOptions, GroupNode
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.store.backup import backup_tables
from agent_dashboard.testing import add_agent, await_until, create_agent, wait_until


def prompts(services, agent_id: str) -> list[str]:
    session = services.runtimes.get("fake").sessions.get(agent_id)
    return list(session.prompts) if session else []


def briefed(services, agent_id: str) -> bool:
    return any(p.startswith("[task]") or "\n[task]" in p for p in prompts(services, agent_id))


async def test_whole_flow_reaches_the_highest_ranking_member(services):
    board = services.get("board")
    project = services.projects.default_id()
    item = board.create("Make the build reproducible", "Pin every tool.\nDocument it.")
    assert item.state == "todo" and item.project is None
    item = board.assign(item.id, project=project)
    group = services.graph.get_node(item.group)
    assert isinstance(group, GroupNode) and group.parent is None
    assert group.name == "Make the build reproducible" and item.state == "staffing"
    assert item.warnings == ["no_agents"]
    worker = add_agent(services, "Worker", parent=group.id)
    reviewer = add_agent(services, "Checker", parent=group.id, options=AgentOptions(rank="mid"))
    item = board.joined(item.id, worker.id)
    assert item.state == "running" and item.lead == reviewer.id
    assert reviewer.id in LEADS
    await board.drain()
    await await_until(lambda: briefed(services, reviewer.id))
    text = next(p for p in prompts(services, reviewer.id) if "[task]" in p)
    assert "Pin every tool." in text and f'"task":"{item.id}"' in text
    assert "Worker (worker)" in text and "Group: Make the build reproducible" in text
    assert not briefed(services, worker.id)
    assert services.sessions.is_running(worker.id)
    # One open item per group.
    second = board.create("Other")
    with pytest.raises(BoardConflict, match="already carries"):
        board.assign(second.id, group=group.id)


def test_group_names_are_short_and_unique(client):
    assert group_name("A " * 40).startswith("A A") and len(group_name("x" * 90)) <= 40
    first = client.post("/api/board/tasks", json={"title": "Fix it"}).json()
    project = client.get("/api/projects").json()[0]["id"]
    second = client.post("/api/board/tasks", json={"title": "Fix it"}).json()
    a = client.post(f"/api/board/tasks/{first['id']}/assign", json={"project": project}).json()
    b = client.post(f"/api/board/tasks/{second['id']}/assign", json={"project": project}).json()
    assert (a["group_name"], b["group_name"]) == ("Fix it", "Fix it 2")
    nodes = {n["id"]: n for n in client.get("/api/network").json()["nodes"]}
    assert nodes[b["group"]]["position"]["x"] > nodes[a["group"]]["position"]["x"]
    # Back to To do: the empty group the board made goes again.
    back = client.post(f"/api/board/tasks/{second['id']}/unassign").json()
    assert back["state"] == "todo" and back["project"] is None
    assert b["group"] not in {n["id"] for n in client.get("/api/network").json()["nodes"]}


def _agent(name: str, **options) -> AgentNode:
    return AgentNode(id=name, name=name, options=AgentOptions(**options))


@pytest.mark.parametrize(
    "members,pin,lead",
    [
        ([_agent("w1"), _agent("w2")], None, "w1"),  # a tie goes to the name
        ([_agent("w1"), _agent("mid", rank="mid")], None, "mid"),
        ([_agent("c", coordinator=True), _agent("m", rank="mid")], None, "c"),  # role breaks ties
        ([_agent("m", manager=True), _agent("t", rank="top")], None, "m"),
        ([_agent("w1"), _agent("top", rank="top")], "w1", "w1"),  # the user's pin
        ([_agent("w1"), _agent("top", rank="top")], "gone", "top"),  # a pin that left
        ([], None, None),
    ],
)
def test_lead_selection(members, pin, lead):
    found = pick_lead(members, pin)
    assert (found.id if found else None) == lead


async def test_handover_to_a_higher_rank(services):
    board = services.get("board")
    item = board.assign(board.create("Port it").id, project=services.projects.default_id())
    worker = add_agent(services, "Worker", parent=item.group)
    item = board.joined(item.id, worker.id)
    await board.drain()
    await await_until(lambda: briefed(services, worker.id))
    boss = add_agent(services, "Boss", parent=item.group, options=AgentOptions(manager=True))
    item = board.joined(item.id, boss.id)
    assert item.lead == boss.id
    await board.drain()
    await await_until(lambda: briefed(services, boss.id))
    assert any("take over the lead" in p and "from Worker" in p for p in prompts(services, boss.id))
    await await_until(
        lambda: any("Boss" in p and "now leads" in p for p in prompts(services, worker.id))
    )
    # A lower rank joining is only announced to the lead.
    helper = add_agent(services, "Helper", parent=item.group)
    item = board.joined(item.id, helper.id)
    assert item.lead == boss.id
    await board.drain()
    await await_until(lambda: any("added Helper" in p for p in prompts(services, boss.id)))
    await await_until(lambda: services.sessions.is_running(helper.id))


async def test_tell_reaches_the_lead(services):
    board = services.get("board")
    item = board.assign(board.create("Speed up").id, project=services.projects.default_id())
    worker = add_agent(services, "Worker", parent=item.group)
    board.joined(item.id, worker.id)
    await board.drain()
    board.tell(item.id, "use the small mesh first")
    await await_until(
        lambda: any("use the small mesh first" in p for p in prompts(services, worker.id))
    )


async def test_continue_starts_the_stopped_members(services):
    board = services.get("board")
    item = board.assign(board.create("Long run").id, project=services.projects.default_id())
    worker = add_agent(services, "Worker", parent=item.group)
    helper = add_agent(services, "Helper", parent=item.group)
    item = board.joined(item.id, worker.id)
    lead = item.lead
    await board.drain()
    await await_until(lambda: services.sessions.is_running(lead))
    for agent in (worker.id, helper.id):
        await services.sessions.stop_agent(agent)
    assert board.close(item.id).state == "done"
    item = board.resume(item.id)
    assert item.state == "running" and item.lead == lead
    await board.drain()
    await await_until(lambda: all(services.sessions.is_running(a) for a in (worker.id, helper.id)))
    todo = board.create("Not yet")
    with pytest.raises(BoardConflict, match="project first"):
        board.resume(todo.id)


async def test_without_autostart_the_user_starts(services):
    board = services.get("board")
    item = board.create("Later", autostart=False)
    item = board.assign(item.id, project=services.projects.default_id())
    worker = add_agent(services, "Worker", parent=item.group)
    assert board.joined(item.id, worker.id).state == "staffing"
    assert board.start(item.id).state == "running"


async def test_max_agents_refuses_tasks_spawn(services):
    services.get("skills").seed_builtins()
    board = services.get("board")
    item = board.create("Small", max_agents=2, autostart=False)
    item = board.assign(item.id, project=services.projects.default_id())
    boss = add_agent(
        services, "Boss", parent=item.group, options=AgentOptions(manager=True, rank="top")
    )
    control = services.get("control")
    await control.handle(boss.id, "tasks.spawn", {"preset": "worker", "start": False})
    with pytest.raises(ControlError, match="allows 2 agents and has 2"):
        await control.handle(boss.id, "tasks.spawn", {"preset": "worker", "start": False})
    # The user is only warned.
    add_agent(services, "Extra", parent=item.group)
    assert "over_limit" in board.view(board.get(item.id)).warnings


async def test_warnings(services):
    board = services.get("board")
    item = board.create("Team")
    item = board.assign(item.id, project=services.projects.default_id())
    a = add_agent(services, "A", parent=item.group)
    add_agent(services, "B", parent=item.group)
    view = board.view(board.get(item.id))
    assert "no_lead" in view.warnings  # nobody among them reaches the others
    services.graph.update_agent(a.id, options=AgentOptions(coordinator=True))
    assert "no_lead" not in board.view(board.get(item.id)).warnings


async def test_group_deleted_on_the_canvas(services):
    board = services.get("board")
    project = services.projects.default_id()
    item = board.assign(board.create("Gone soon", "keep me").id, project=project)
    services.graph.mutate(lambda s: s.remove_node(item.group))
    again = board.get(item.id)
    assert (again.state, again.group, again.project) == ("todo", None, project)
    assert again.description == "keep me"
    done = board.assign(board.create("Finished").id, project=project)
    worker = add_agent(services, "Worker", parent=done.group)
    board.joined(done.id, worker.id)
    board.close(done.id)
    services.graph.mutate(lambda s: s.remove_node(done.group))
    assert (board.get(done.id).state, board.get(done.id).group) == ("done", None)
    await board.drain()


def test_delete_with_its_group_needs_confirmation(client):
    project = client.get("/api/projects").json()[0]["id"]
    item = client.post("/api/board/tasks", json={"title": "Throw away", "project": project}).json()
    create_agent(client, "w", parent=item["group"])
    refused = client.delete(f"/api/board/tasks/{item['id']}", params={"delete_group": True})
    assert refused.status_code == 409
    assert refused.json()["detail"]["needs_confirm"]
    assert "1 agent" in refused.json()["detail"]["message"]
    done = client.delete(
        f"/api/board/tasks/{item['id']}", params={"delete_group": True, "confirm": True}
    )
    assert done.status_code == 200 and item["group"] in done.json()["removed"]
    assert client.get("/api/board").json()["tasks"] == []


def test_http_flow_and_track(client):
    project = client.get("/api/projects").json()[0]["id"]
    group = client.post(
        "/api/nodes", json={"kind": "group", "name": "Manual", "project": project}
    ).json()
    board = client.get("/api/board").json()
    assert [g["name"] for g in board["projects"][0]["groups"]] == ["Manual"]
    tracked = client.post("/api/board/track", json={"group": group["id"]})
    assert tracked.status_code == 201, tracked.text
    assert tracked.json()["state"] == "staffing" and tracked.json()["description"] == ""
    assert client.get("/api/board").json()["projects"][0]["groups"] == []
    again = client.post("/api/board/track", json={"group": group["id"]})
    assert again.status_code == 409
    item = client.post("/api/board/tasks", json={"title": "Via HTTP"}).json()
    assert client.post(f"/api/board/tasks/{item['id']}/start").status_code == 409
    patched = client.patch(
        f"/api/board/tasks/{item['id']}", json={"difficulty": 4, "description": "more"}
    ).json()
    assert (patched["difficulty"], patched["difficulty_by"]) == (4, "user")
    item = client.post(f"/api/board/tasks/{item['id']}/assign", json={"project": project}).json()
    worker = create_agent(client, "w", parent=item["group"])
    joined = client.post(f"/api/board/tasks/{item['id']}/joined", json={"agent": worker["id"]})
    assert joined.json()["state"] == "running" and joined.json()["lead"] == worker["id"]
    wait_until(lambda: client.get(f"/api/nodes/{worker['id']}").json()["state"] == "idle")
    closed = client.post(f"/api/board/tasks/{item['id']}/close", json={"stop_agents": True})
    assert closed.json()["state"] == "done"
    wait_until(lambda: client.get(f"/api/nodes/{worker['id']}").json()["state"] == "stopped")
    assert client.post(f"/api/board/tasks/{item['id']}/reopen").json()["state"] == "running"


def test_events_follow_changes(client):
    project = client.get("/api/projects").json()[0]["id"]
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        item = client.post("/api/board/tasks", json={"title": "Watch", "project": project}).json()
        create_agent(client, "w", parent=item["group"])

        def updated_with_member():
            while True:
                event = ws.receive_json()
                if event["type"] == "board.updated" and event["data"]["metrics"]["agents"] == 1:
                    return event

        assert updated_with_member()["data"]["id"] == item["id"]
        client.delete(f"/api/board/tasks/{item['id']}")
        while (event := ws.receive_json())["type"] != "board.deleted":
            pass
        assert event["data"] == {"id": item["id"]}


async def test_token_estimate_counts_a_reading_once(services):
    agent = add_agent(services, "w")
    for used in (100, 100, 100, 250, 250, 250, 260, 100):
        services.sessions.record(agent.id, None, SessionEvent(kind="usage", data={"used": used}))
    assert TokenEstimate(services.store).total(agent.id) == 100 + 250 + 260 + 100
    board = services.get("board")
    estimate = board.tokens
    before = estimate.total(agent.id)
    services.sessions.record(agent.id, None, SessionEvent(kind="usage", data={"used": 100}))
    assert estimate.total(agent.id) == before  # the same reading again
    services.sessions.record(agent.id, None, SessionEvent(kind="usage", data={"used": 300}))
    assert estimate.total(agent.id) == before + 300


async def test_token_estimate_counts_calls_and_what_is_new(services):
    board = services.get("board")
    item = board.create("Bench", autostart=False)
    item = board.assign(item.id, project=services.projects.default_id())
    agent = add_agent(services, "w", parent=item.group)
    assert board.tokens.tally(agent.id).calls == 0  # seeded now: the readings below arrive live
    # Repeats count once; growth is new; the drop of a compaction adds nothing new; a new session
    # starts from its first reading.
    readings = [
        ("s1", 39_000),
        ("s1", 39_000),
        ("s1", 45_000),
        ("s1", 45_000),
        ("s1", 86_000),
        ("s1", 20_000),
        ("s1", 26_000),
        ("s2", 10_000),
    ]
    for session, used in readings:
        services.sessions.record(agent.id, session, SessionEvent(kind="usage", data={"used": used}))
    read = 39_000 + 45_000 + 86_000 + 20_000 + 26_000 + 10_000
    new = 39_000 + 6_000 + 41_000 + 0 + 6_000 + 10_000
    seeded = TokenEstimate(services.store).tally(agent.id)
    assert (seeded.read, seeded.calls, seeded.new) == (read, 6, new)
    live = board.tokens.tally(agent.id)  # kept current from the events
    assert (live.read, live.calls, live.new) == (read, 6, new)
    metrics = board.view(board.get(item.id)).metrics
    assert (metrics.tokens, metrics.calls, metrics.tokens_new) == (read, 6, new)


def test_board_tasks_follow_their_project_in_backups():
    tables = backup_tables()
    assert tables.project["board_tasks"] == ("graph", "project = :project")
    assert tables.general["board_tasks"] == "project IS NULL"
