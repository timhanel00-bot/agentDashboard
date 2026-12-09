"""Permission flow, paged history and session continuity (WP-F) against FakeRuntime."""

from fastapi.testclient import TestClient

from agent_dashboard.app import create_app
from agent_dashboard.testing import add_agent, await_until, create_agent, run_turn, wait_until


class StubAttention:
    """Stand-in for WP-C's ``attention`` service, so the test does not depend on its timing."""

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


def _stub(services) -> StubAttention:
    stub = StubAttention()
    services.extras["attention"] = stub
    return stub


async def test_permission_raises_and_resolves_attention(services):
    stub = _stub(services)
    agent = add_agent(services, "p")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "permission run rm -rf build")
    await await_until(lambda: stub.items)
    item = next(iter(stub.items.values()))
    assert item["kind"] == "permission" and "rm -rf build" in item["summary"]
    assert services.graph.get_agent(agent.id).state == "waiting"
    pending = services.sessions.pending_permissions(agent.id)
    await services.sessions.respond_permission(agent.id, pending[0]["id"], "allow")
    await await_until(lambda: item["resolved"] and services.sessions.is_idle(agent.id))
    rows = services.sessions.transcript(agent.id)
    response = [r for r in rows if r.kind == "permission_response"]
    assert response[0].data == {"id": pending[0]["id"], "choice": "allow"}
    text = "".join(r.data["text"] for r in rows if r.kind == "agent_text")
    assert "permission allow" in text


async def test_cancel_voids_pending_permission(services):
    stub = _stub(services)
    agent = add_agent(services, "p")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "permission write file")
    await await_until(lambda: stub.items)
    await services.sessions.cancel(agent.id)
    await await_until(lambda: services.sessions.is_idle(agent.id))
    assert services.graph.get_agent(agent.id).state == "idle"
    assert services.sessions.pending_permissions(agent.id) == []
    rows = services.sessions.transcript(agent.id)
    assert [r.data["choice"] for r in rows if r.kind == "permission_response"] == [None]
    await await_until(lambda: all(i["resolved"] for i in stub.items.values()))


async def test_stop_resolves_open_items_and_unrestricted_is_handled(services):
    stub = _stub(services)
    agent = add_agent(services, "free", unrestricted=True)
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "permission edit")
    await await_until(lambda: stub.items)
    assert "unrestricted" in next(iter(stub.items.values()))["summary"]
    await services.sessions.stop_agent(agent.id)
    assert all(i["resolved"] for i in stub.items.values())


async def test_permission_without_attention_service(services):
    services.extras.pop("attention", None)
    agent = add_agent(services, "p")
    await services.sessions.start_agent(agent.id)
    services.sessions.enqueue(agent.id, "permission x")
    await await_until(lambda: services.sessions.pending_permissions(agent.id))
    request = services.sessions.pending_permissions(agent.id)[0]
    await services.sessions.respond_permission(agent.id, request["id"], "reject")
    await await_until(lambda: services.sessions.is_idle(agent.id))


def test_permission_over_http(client, app):
    stub = _stub(app.state.services)
    agent_id = create_agent(client, "p")["id"]
    client.post(f"/api/agents/{agent_id}/start")
    client.post(f"/api/agents/{agent_id}/prompt", json={"text": "permission deploy"})
    status = wait_until(
        lambda: (
            (s := client.get(f"/api/agents/{agent_id}/status").json())["pending_permissions"] and s
        )
    )
    request = status["pending_permissions"][0]
    assert [o["id"] for o in request["options"]] == ["allow", "reject"]
    response = client.post(
        f"/api/agents/{agent_id}/permission", json={"request_id": request["id"], "choice": "allow"}
    )
    assert response.status_code == 204
    wait_until(lambda: client.get(f"/api/agents/{agent_id}/status").json()["state"] == "idle")
    wait_until(lambda: all(i["resolved"] for i in stub.items.values()))
    again = client.post(
        f"/api/agents/{agent_id}/permission", json={"request_id": request["id"], "choice": "allow"}
    )
    assert again.status_code == 409


def test_history_pages_backwards(client):
    agent_id = create_agent(client, "h")["id"]
    client.post(f"/api/agents/{agent_id}/start")
    for i in range(4):
        run_turn(client, agent_id, f"turn {i}")
    everything = client.get(f"/api/agents/{agent_id}/transcript").json()
    page = client.get(f"/api/agents/{agent_id}/history", params={"limit": 5}).json()
    assert page["has_more"] and [e["seq"] for e in page["entries"]] == [
        e["seq"] for e in everything[-5:]
    ]
    collected = page["entries"]
    while page["has_more"]:
        page = client.get(
            f"/api/agents/{agent_id}/history",
            params={"limit": 5, "before": collected[0]["seq"]},
        ).json()
        collected = page["entries"] + collected
    assert [e["seq"] for e in collected] == [e["seq"] for e in everything]
    assert client.get("/api/agents/nope/history").status_code == 404


def test_transcript_and_session_survive_app_restart(dashboard_home):
    with TestClient(create_app(), base_url="http://127.0.0.1") as first:
        agent_id = create_agent(first, "keep")["id"]
        first.post(f"/api/agents/{agent_id}/start")
        run_turn(first, agent_id, "remember me")
        session_id = first.get(f"/api/agents/{agent_id}/status").json()["session_id"]
    with TestClient(create_app(), base_url="http://127.0.0.1") as second:
        # The in-process fake runtime does not survive a restart, so the agent is stopped ...
        wait_until(lambda: second.get(f"/api/nodes/{agent_id}").json()["state"] == "stopped")
        page = second.get(f"/api/agents/{agent_id}/history").json()
        assert any(e["data"].get("text") == "remember me" for e in page["entries"])
        # ... and starting it resumes the stored session.
        second.post(f"/api/agents/{agent_id}/start")
        assert second.get(f"/api/agents/{agent_id}/status").json()["session_id"] == session_id
