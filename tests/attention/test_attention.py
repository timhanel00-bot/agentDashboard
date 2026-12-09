def test_attention_endpoints(client):
    from agent_dashboard.testing import create_agent

    a = create_agent(client, "alice")
    service = client.app.state.services.get("attention")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        item = service.raise_item(a["id"], "blocker", "stuck")
        assert service.raise_item(a["id"], "blocker", "stuck").id == item.id
        assert client.get("/api/attention").json()[0]["id"] == item.id
        resolved = client.post(f"/api/attention/{item.id}/resolve").json()
        assert resolved["resolved_at"]
        types = []
        while "attention.resolved" not in types:
            types.append(ws.receive_json()["type"])
        assert "attention.created" in types
    assert client.get("/api/attention").json() == []
    assert len(client.get("/api/attention", params={"open_only": False}).json()) == 1
    assert client.post("/api/attention/nope/resolve").status_code == 404
