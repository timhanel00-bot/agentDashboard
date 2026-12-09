"""A feature package is wired in by discovery alone: router, hooks, tasks, tables, runtime."""

import sys
import textwrap

import pytest
from fastapi.testclient import TestClient

import agent_dashboard
import agent_dashboard.runtime
from agent_dashboard.app import create_app

DEMO_FEATURE = """
import asyncio
from fastapi import APIRouter
from agent_dashboard.services import ServicesDep

router = APIRouter()
calls = []

def register(services):
    calls.append("register")
    services.provide("demo", {"hello": "world"})
    services.bus.subscribe("node", lambda e: calls.append(e.type))

async def startup(services):
    calls.append("startup")

async def shutdown(services):
    calls.append("shutdown")

async def ticker(services):
    calls.append("task")
    while True:
        await asyncio.sleep(1)

background_tasks = [ticker]

@router.get("/api/demo")
async def demo(services: ServicesDep):
    services.store.execute("INSERT INTO demo_things(id) VALUES('x')")
    rows = services.store.query("SELECT id FROM demo_things")
    return {"rows": [r["id"] for r in rows], "service": services.get("demo")}
"""

DEMO_RUNTIME = """
from agent_dashboard.runtime.fake import FakeRuntime

class DemoRuntime(FakeRuntime):
    name = "demo"

def register(services):
    services.runtimes.register(DemoRuntime(services.config))
"""


@pytest.fixture
def demo_packages(tmp_path, monkeypatch):
    root = tmp_path / "ext"
    (root / "demo").mkdir(parents=True)
    (root / "demo" / "__init__.py").write_text("")
    (root / "demo" / "feature.py").write_text(textwrap.dedent(DEMO_FEATURE))
    (root / "demo" / "tables.py").write_text('MIGRATIONS = ["CREATE TABLE demo_things (id TEXT)"]')
    (root / "broken").mkdir()
    (root / "broken" / "__init__.py").write_text("")
    (root / "broken" / "feature.py").write_text("raise ImportError('work in progress')")
    rt = tmp_path / "rt"
    (rt / "demo_rt").mkdir(parents=True)
    (rt / "demo_rt" / "__init__.py").write_text("")
    (rt / "demo_rt" / "feature.py").write_text(textwrap.dedent(DEMO_RUNTIME))
    monkeypatch.setattr(agent_dashboard, "__path__", [*agent_dashboard.__path__, str(root)])
    monkeypatch.setattr(
        agent_dashboard.runtime, "__path__", [*agent_dashboard.runtime.__path__, str(rt)]
    )
    yield
    for name in list(sys.modules):
        if name.startswith(("agent_dashboard.demo", "agent_dashboard.broken")) or (
            name.startswith("agent_dashboard.runtime.demo_rt")
        ):
            del sys.modules[name]


def test_feature_package_is_discovered(demo_packages):
    app = create_app()
    from agent_dashboard.demo import feature as demo

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/demo").json() == {"rows": ["x"], "service": {"hello": "world"}}
        client.post("/api/nodes", json={"kind": "group", "name": "g"})
        health = client.get("/api/health").json()
        assert "demo" in health["features"] and "runtime.demo_rt" in health["features"]
        assert "broken" in health["failed"]
        names = [r["name"] for r in client.get("/api/runtimes").json()]
        assert names == ["fake", "demo"]
        node = client.post(
            "/api/nodes", json={"kind": "agent", "name": "a", "runtime": "demo"}
        ).json()
        assert client.post(f"/api/agents/{node['id']}/start").json()["state"] == "idle"
    assert demo.calls[:3] == ["register", "startup", "task"]
    assert "node.created" in demo.calls
    assert demo.calls[-1] == "shutdown"
