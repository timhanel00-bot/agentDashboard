"""Shared fixtures. Every test runs with AGENT_DASHBOARD_HOME in a fresh temp directory.

Package-specific fixtures belong in ``tests/<package>/conftest.py``, not here.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent_dashboard.app import create_app


@pytest.fixture(autouse=True)
def dashboard_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("AGENT_DASHBOARD_HOME", str(home))
    monkeypatch.delenv("AGENT_DASHBOARD_DEFAULT_RUNTIME", raising=False)
    monkeypatch.setenv("TEROK_PYTHON", "")  # tests never reach a real terok (WP-B)
    monkeypatch.delenv("TEROK_PATH", raising=False)
    monkeypatch.setenv("AGENT_DASHBOARD_AUTO_ORCHESTRATOR", "0")  # tests start empty (WP-D)
    # Tests never reach a real computeMCP gateway (PLAN.md 7.2); bridge tests install a fake.
    monkeypatch.setenv("AGENT_DASHBOARD_COMPUTEMCP_CONFIG", str(tmp_path / "no-computemcp"))
    monkeypatch.setenv("AGENT_DASHBOARD_COMPUTEMCP_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("AGENT_DASHBOARD_COMPUTEMCP_TOKEN", raising=False)
    return home


@pytest.fixture
def app(dashboard_home):
    return create_app()


@pytest.fixture
def client(app):
    """HTTP client with lifespan (startup hooks and background tasks run)."""
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.fixture
async def services(app):
    """Services of a fresh app, for async tests that call services directly (no lifespan)."""
    yield app.state.services
    await app.state.services.sessions.shutdown()
    app.state.services.store.close()
