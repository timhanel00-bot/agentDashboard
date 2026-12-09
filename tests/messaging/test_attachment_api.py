"""The user opens attachments (PLAN.md 11.9): served from the host copy, never as active
content on the dashboard's origin."""

from agent_dashboard.messaging.attachments import OutboxFiles
from agent_dashboard.messaging.mailbox import Mailbox
from agent_dashboard.testing import create_agent, wait_until


def test_user_opens_attachments(client, app):
    services = app.state.services
    a = create_agent(client, name="alice")
    b = create_agent(client, name="bob")
    client.post("/api/edges", json={"a": {"node": a["id"]}, "b": {"node": b["id"]}})
    for agent in (a, b):
        assert client.post(f"/api/agents/{agent['id']}/start").status_code < 300
    wait_until(lambda: services.graph.get_agent(a["id"]).runtime_ref)
    fake = services.runtimes.get("fake")
    box = fake.mailbox_dir(services.graph.get_agent(a["id"]))
    folder = box / "outbox" / "files" / "e1"
    folder.mkdir(parents=True)
    (folder / "page.html").write_text("<script>alert(1)</script>")
    (folder / "plot.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    (folder / "blob.bin").write_bytes(b"\x00\xff" * 10)
    router = services.get("messaging")
    message = router.send(
        a["id"],
        "bob",
        "see attached",
        files=OutboxFiles(Mailbox(box), "e1", ["page.html", "plot.png", "blob.bin"]),
    )
    listed = client.get(f"/api/messages/{message.id}").json()
    assert [f["name"] for f in listed["attachments"]] == ["page.html", "plot.png", "blob.bin"]
    html = client.get(f"/api/messages/{message.id}/files/0")
    assert html.status_code == 200
    assert html.headers["content-type"].startswith("text/plain")
    assert html.headers["x-content-type-options"] == "nosniff"
    assert html.headers["content-security-policy"] == "sandbox"
    png = client.get(f"/api/messages/{message.id}/files/1")
    assert (
        png.headers["content-type"] == "image/png"
        and "inline" in png.headers["content-disposition"]
    )
    blob = client.get(f"/api/messages/{message.id}/files/2")
    assert blob.headers["content-type"] == "application/octet-stream"
    assert "attachment" in blob.headers["content-disposition"]
    assert client.get(f"/api/messages/{message.id}/files/3").status_code == 404
    assert client.get("/api/messages/nope/files/0").status_code == 404
