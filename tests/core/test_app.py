import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from agent_dashboard.config import is_loopback_host, load_config
from agent_dashboard.events import EventBus
from agent_dashboard.security import host_without_port, origin_allowed
from agent_dashboard.store import Store


def test_health_lists_core_features(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert {"graph", "runtime", "sessions"} <= set(body["features"])


def test_config_honours_home_override(dashboard_home):
    cfg = load_config()
    assert cfg.state_dir == dashboard_home / "state"
    assert cfg.config_dir == dashboard_home / "config"
    assert cfg.db_path == dashboard_home / "state" / "dashboard.db"


def test_xdg_paths(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENT_DASHBOARD_HOME")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    cfg = load_config()
    assert cfg.state_dir == tmp_path / "data" / "agentDashboard"
    assert cfg.config_dir == tmp_path / "cfg" / "agentDashboard"


@pytest.mark.parametrize(
    "host,ok",
    [
        ("127.0.0.1", True),
        ("localhost", True),
        ("[::1]", True),
        ("127.0.0.2", True),
        ("example.com", False),
        ("192.168.1.2", False),
        ("0.0.0.0", False),
    ],
)
def test_loopback_names(host, ok):
    assert is_loopback_host(host) is ok


def test_host_and_origin_parsing():
    assert host_without_port("127.0.0.1:8737") == "127.0.0.1"
    assert host_without_port("[::1]:8737") == "[::1]"
    assert origin_allowed("http://localhost:5173", "127.0.0.1:8737")
    assert not origin_allowed("http://evil.example", "127.0.0.1:8737")
    assert not origin_allowed("null", "127.0.0.1:8737")


def test_foreign_host_and_origin_rejected(app):
    with TestClient(app, base_url="http://evil.example") as c:
        assert c.get("/api/health").status_code == 403
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/health", headers={"Origin": "http://evil.example"}).status_code == 403
        assert c.get("/api/health", headers={"Origin": "http://localhost:5173"}).status_code == 200
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(
                "ws://127.0.0.1/ws", headers={"Origin": "http://evil.example"}
            ) as ws:
                ws.receive_json()


def test_websocket_carries_events(client, app):
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        client.post("/api/nodes", json={"kind": "group", "name": "g"})
        event = ws.receive_json()
        assert event["type"] == "node.created"
        assert event["data"]["name"] == "g"
        assert event["ts"]


def test_openapi_served(client):
    schema = client.get("/api/openapi.json").json()
    assert "/api/network" in schema["paths"]


async def test_event_bus_prefix_subscription():
    bus = EventBus()
    seen, seen_async = [], []

    async def async_handler(event):
        seen_async.append(event.type)

    bus.subscribe("node", lambda e: seen.append(e.type))
    bus.subscribe("*", async_handler)
    bus.publish("node.created", {"id": "x"})
    bus.publish("nodes.other")
    bus.publish("edge.created")
    await bus.drain()
    assert seen == ["node.created"]
    assert seen_async == ["node.created", "nodes.other", "edge.created"]


def test_store_migrations_are_incremental(tmp_path):
    store = Store(tmp_path / "x.db")
    store.migrate({"pkg.tables": ["CREATE TABLE a (id TEXT)"]})
    store.migrate({"pkg.tables": ["CREATE TABLE a (id TEXT)", "ALTER TABLE a ADD COLUMN b TEXT"]})
    store.execute("INSERT INTO a(id, b) VALUES('1', '2')")
    assert store.query_one("SELECT b FROM a")["b"] == "2"
    with pytest.raises(RuntimeError):
        with store.tx():
            store.execute("INSERT INTO a(id) VALUES('rolled back')")
            raise RuntimeError
    assert len(store.query("SELECT * FROM a")) == 1


@pytest.mark.parametrize(
    "origin,host,ok",
    [
        ("http://127.0.0.1:8737", "127.0.0.1:8737", True),  # the app's own origin
        ("http://localhost:8737", "127.0.0.1:8737", True),
        ("http://127.0.0.1", "127.0.0.1", True),
        ("http://127.0.0.1:5173", "127.0.0.1:8737", True),  # the Vite dev server
        ("http://localhost:5173", "127.0.0.1:8737", True),
        ("http://127.0.0.1:9999", "127.0.0.1:8737", False),  # another local app (finding 15)
        ("http://localhost:3000", "127.0.0.1:8737", False),
        ("http://127.0.0.1", "127.0.0.1:8737", False),
        ("https://127.0.0.1:8737", "127.0.0.1:8737", False),
        ("http://evil.example:8737", "127.0.0.1:8737", False),
    ],
)
def test_origin_must_be_own_or_dev_origin(origin, host, ok):
    assert origin_allowed(origin, host) is ok


def test_dev_origin_override(monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_DEV_ORIGIN", "http://127.0.0.1:6000")
    assert origin_allowed("http://127.0.0.1:6000", "127.0.0.1:8737")
    assert not origin_allowed("http://127.0.0.1:5173", "127.0.0.1:8737")


def test_other_local_port_rejected_over_http(app):
    with TestClient(app, base_url="http://127.0.0.1:8737") as c:
        assert c.get("/api/health", headers={"Origin": "http://127.0.0.1:8737"}).status_code == 200
        assert c.get("/api/health", headers={"Origin": "http://127.0.0.1:9999"}).status_code == 403
