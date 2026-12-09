"""Subagents (PLAN.md 11.4) end to end against FakeRuntime's ``spawn`` directive."""

from __future__ import annotations

import pytest

from agent_dashboard.sessions.service import SessionError
from agent_dashboard.sessions.subagents import service as subagent_module
from agent_dashboard.testing import add_agent, await_until, create_agent, wait_until


class StubAttention:
    def __init__(self):
        self.items: dict[str, dict] = {}

    def raise_item(self, agent_id, kind, summary):
        item = {"id": f"att{len(self.items)}", "agent": agent_id, "kind": kind, "summary": summary}
        self.items[item["id"]] = {**item, "resolved": False}
        return item

    def resolve(self, item_id):
        self.items[item_id]["resolved"] = True

    def list(self, open_only=False):
        return [i for i in self.items.values() if not (open_only and i["resolved"])]


def subs(services, agent_id=None):
    return services.get("subagents").list(agent=agent_id)


def by_title(services, title):
    return next(s for s in subs(services) if s.title == title)


def kinds(rows):
    return [r.kind for r in rows]


async def start(services, name="parent"):
    agent = add_agent(services, name)
    await services.sessions.start_agent(agent.id)
    return agent


async def test_foreground_subagent_is_attributed_to_itself(services):
    agent = await start(services)
    services.sessions.enqueue(
        agent.id, "hello\nspawn Researcher: Explore\n  think digging\n  tool grep\n  found it"
    )
    await await_until(lambda: services.sessions.is_idle(agent.id))
    [sub] = subs(services, agent.id)
    assert sub.title == "Researcher" and sub.description == "Explore"
    assert sub.state == "finished" and sub.parent_subagent is None
    assert sub.project == agent.project and "think digging" in sub.prompt
    assert "found it" in sub.result
    own = services.get("subagents").transcript(sub.id)
    assert kinds(own)[0] == "user_message" and own[0].data["source"] == "parent"
    assert {"agent_thought", "tool_call", "tool_update", "agent_text"} <= set(kinds(own))
    parent_rows = services.sessions.transcript(agent.id)
    parent_text = "".join(r.data["text"] for r in parent_rows if r.kind == "agent_text")
    assert "hello" in parent_text and "Researcher done" in parent_text
    assert "digging" not in parent_text and "found it" not in parent_text
    markers = [r for r in parent_rows if r.kind.startswith("subagent_")]
    assert [m.kind for m in markers] == ["subagent_started", "subagent_finished"]
    assert markers[0].data["node"] == sub.id and markers[1].data["status"] == "finished"
    # The subagent is not a graph node and not counted anywhere agents are.
    state = services.graph.load()
    assert sub.id not in state.nodes
    assert sub.id not in services.graph.scope(agent.id)


async def test_parallel_and_nested_background_subagents(services):
    agent = await start(services)
    services.sessions.enqueue(
        agent.id,
        "spawn bg Alpha\n  sleep 0.3\n  spawn Inner\n    alpha inner\n  alpha done\n"
        "spawn bg Beta\n  sleep 0.3\n  beta done\n"
        "spawn Fore\n  fore done",
    )
    # The parent's turn ends while its background subagents still work.
    await await_until(lambda: services.sessions.is_idle(agent.id))
    assert services.graph.get_agent(agent.id).state == "idle"
    assert by_title(services, "Alpha").state == "working"
    assert by_title(services, "Beta").state == "working"
    assert by_title(services, "Fore").state == "finished"
    await await_until(
        lambda: all(s.state == "finished" for s in subs(services)) and len(subs(services)) == 4
    )
    inner = by_title(services, "Inner")
    assert inner.parent_subagent == by_title(services, "Alpha").id
    assert inner.parent_agent == agent.id
    assert by_title(services, "Alpha").background


async def test_failing_subagent(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn Breaker\n  fail disk full")
    await await_until(lambda: subs(services) and subs(services)[0].state == "failed")
    sub = subs(services)[0]
    assert sub.error == "disk full"
    await await_until(lambda: services.sessions.is_idle(agent.id))
    finished = [r for r in services.sessions.transcript(agent.id) if r.kind == "subagent_finished"]
    assert finished[0].data["status"] == "failed"


async def test_subagent_permission_does_not_block_parent_state(services):
    stub = StubAttention()
    services.extras["attention"] = stub
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Asker\n  permission rm -rf /tmp/x\n  asked")
    await await_until(lambda: subs(services) and subs(services)[0].state == "waiting")
    await await_until(lambda: services.sessions.is_idle(agent.id))
    assert services.graph.get_agent(agent.id).state == "idle"
    assert services.sessions.pending_permissions(agent.id) == []
    await await_until(lambda: any(i["kind"] == "permission" for i in stub.items.values()))
    item = next(i for i in stub.items.values() if i["kind"] == "permission")
    assert item["agent"] == agent.id and "Asker" in item["summary"]
    sub = subs(services)[0]
    request = sub.pending_permissions[0]
    await services.get("subagents").respond_permission(sub.id, request["id"], "allow")
    await await_until(lambda: subs(services)[0].state == "finished")
    assert item["resolved"]
    assert "permission allow" in subs(services)[0].result
    rows = services.get("subagents").transcript(sub.id)
    assert any(r.kind == "permission_response" and r.data["choice"] == "allow" for r in rows)


async def test_stop_a_subagent(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Sleeper\n  sleep 30")
    await await_until(lambda: subs(services))
    sub = subs(services)[0]
    assert sub.can_cancel
    await services.get("subagents").cancel(sub.id)
    await await_until(lambda: subs(services)[0].state == "failed")
    assert subs(services)[0].error == "cancelled"
    with pytest.raises(SessionError):
        await services.get("subagents").cancel(sub.id)


async def test_message_is_relayed_through_the_idle_parent(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Worker\n  sleep 0.5\n  working")
    await await_until(lambda: subs(services) and services.sessions.is_idle(agent.id))
    sub = subs(services)[0]
    relay = await services.get("subagents").send_message(sub.id, "also check the logs")
    assert relay.via == "prompt"
    # The parent's prompt names the subagent and its address, and says to pass it on.
    fake = services.runtimes.get("fake").sessions[agent.id]
    await await_until(lambda: any("also check the logs" in p for p in fake.prompts))
    relayed = [p for p in fake.prompts if "also check the logs" in p][0]
    assert "SendMessage" in relayed and sub.address in relayed
    await await_until(lambda: subs(services)[0].relays[0].state == "forwarded")
    await await_until(lambda: subs(services)[0].state == "finished")
    assert "got: also check the logs" in subs(services)[0].result


async def test_message_steers_a_running_parent_turn(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Worker\n  sleep 0.5\n  working\nsleep 0.5")
    await await_until(lambda: subs(services))
    sub = subs(services)[0]
    relay = await services.get("subagents").send_message(sub.id, "hurry")
    assert relay.via == "steering" and relay.state == "handed_over"
    await await_until(lambda: subs(services)[0].relays[0].state == "forwarded")


async def test_message_to_a_finished_subagent_resumes_it(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn Quick\n  quick")
    await await_until(lambda: subs(services) and subs(services)[0].state == "finished")
    await await_until(lambda: services.sessions.is_idle(agent.id))
    sub = subs(services)[0]
    await services.get("subagents").send_message(sub.id, "once more")
    await await_until(lambda: subs(services)[0].relays[0].state == "forwarded")
    await await_until(lambda: "once more" in subs(services)[0].result)
    started = [r for r in services.sessions.transcript(agent.id) if r.kind == "subagent_started"]
    assert started[-1].data["resumed"] is True


async def test_parent_stop_ends_its_subagents(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Long\n  sleep 30")
    await await_until(lambda: subs(services))
    await services.sessions.stop_agent(agent.id)
    sub = subs(services)[0]
    assert sub.state == "failed" and "parent" in sub.error
    with pytest.raises(SessionError):
        await services.get("subagents").send_message(sub.id, "hello")


async def test_deleting_the_parent_deletes_its_subagents(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn Short\n  ok")
    await await_until(lambda: subs(services) and subs(services)[0].state == "finished")
    sub_id = subs(services)[0].id
    await services.sessions.dispose_agent(agent.id)
    services.graph.mutate(lambda s: s.remove_node(agent.id))
    await await_until(lambda: not subs(services))
    assert services.sessions.transcript(sub_id) == []


async def test_old_finished_subagents_are_pruned(services, monkeypatch):
    monkeypatch.setattr(subagent_module, "KEEP_FINISHED", 2)
    agent = await start(services)
    for i in range(4):
        services.sessions.enqueue(agent.id, f"spawn Job{i}\n  ok")
    await await_until(lambda: services.sessions.is_idle(agent.id))
    titles = [s.title for s in subs(services)]
    assert len(titles) <= 3 and "Job3" in titles and "Job0" not in titles


async def test_stale_working_subagents_fail_at_startup(services):
    agent = await start(services)
    services.sessions.enqueue(agent.id, "spawn bg Long\n  sleep 30")
    await await_until(lambda: subs(services))
    services.get("subagents").end_all_stale()
    assert subs(services)[0].state == "failed"


def test_api_lists_subagents_and_refuses_edges(client):
    a = create_agent(client, "A")
    b = create_agent(client, "B")
    assert client.post(f"/api/agents/{a['id']}/start").status_code == 200
    client.post(f"/api/agents/{a['id']}/prompt", json={"text": "spawn Helper: Explore\n  helping"})
    rows = wait_until(
        lambda: [
            s
            for s in client.get("/api/subagents", params={"project": a["project"]}).json()
            if s["state"] == "finished"
        ]
    )
    sub = rows[0]
    assert sub["kind"] == "subagent" and sub["parent_agent"] == a["id"]
    assert client.get(f"/api/subagents/{sub['id']}").json()["title"] == "Helper"
    transcript = client.get(f"/api/subagents/{sub['id']}/transcript").json()
    assert transcript[0]["kind"] == "user_message"
    # Nothing can be connected to a subagent.
    edge = client.post(
        "/api/edges", json={"scope": None, "a": {"node": a["id"]}, "b": {"node": sub["id"]}}
    )
    assert edge.status_code == 400 and "subagent" in edge.json()["detail"]
    # Not a node of the network either.
    network = client.get("/api/network").json()
    assert sub["id"] not in {n["id"] for n in network["nodes"]}
    assert client.post(f"/api/subagents/{sub['id']}/cancel").status_code == 409
    assert client.get("/api/subagents/nope").status_code == 404
    assert b["id"]
