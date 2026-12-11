"""The gateway's socket in the client kit, from the MCP server in a container to the gateway."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_dashboard.bridge import mounts

# Stands in for computeMCP: asks the gateway it was given, and posts something large.
CLIENT = """
import os, urllib.request
url = os.environ["COMPUTEMCP_GATEWAY"]
for body in (None, b"x" * 300_000):
    request = urllib.request.Request(url + "/v1/health", body, {"X-Token": "secret"})
    print(urllib.request.urlopen(request, timeout=10).read().decode())
"""


@pytest.fixture
def gateway(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            size = len(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            answer = f"{self.path} {self.headers['X-Token']} {size}".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(
        "AGENT_DASHBOARD_COMPUTEMCP_URL", f"http://127.0.0.1:{server.server_address[1]}"
    )
    yield server
    server.shutdown()


def run_client(kit, tmp_path) -> subprocess.CompletedProcess:
    """``bin/mcp-server.py`` as the container runs it, with the kit where it is here."""
    package = tmp_path / "lib" / "compute_mcp"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("")
    (package / "mcp_server.py").write_text(CLIENT)
    script = (kit / "bin" / "mcp-server.py").read_text()
    local = tmp_path / "server.py"
    local.write_text(script.replace(f"{mounts.KIT_TARGET}/", f"{kit}/"))
    env = {**os.environ, "PYTHONPATH": str(tmp_path / "lib")}
    env.pop("COMPUTEMCP_GATEWAY", None)
    return subprocess.run(
        [sys.executable, "-B", str(local)], env=env, capture_output=True, text=True, timeout=60
    )


def wait_for(path) -> None:
    deadline = time.monotonic() + 10
    while not path.exists():
        assert time.monotonic() < deadline, f"no {path}"
        time.sleep(0.02)


def test_a_container_reaches_the_gateway_through_the_kit(client, gateway, tmp_path):
    kit = client.app.state.services.get("bridge").kit
    wait_for(kit / mounts.SOCKET)
    mounts.write_scripts(kit)
    short = tmp_path / "k"  # the container has the kit at a short path
    short.symlink_to(kit)
    done = run_client(short, tmp_path)
    assert done.stdout.split("\n")[:2] == ["/v1/health secret 0", "/v1/health secret 300000"], done
    gateway.shutdown()
    gateway.server_close()
    assert run_client(short, tmp_path).returncode != 0
    assert client.get("/api/health").status_code == 200


def test_an_older_kit_gets_the_new_programs(tmp_path):
    (tmp_path / "bin").mkdir()
    launcher = tmp_path / "bin" / "computemcp-mcp"
    launcher.write_text("old")
    mounts.write_scripts(tmp_path)
    assert launcher.read_text() == mounts.LAUNCHER_SCRIPT and os.access(launcher, os.X_OK)
    assert sorted(p.name for p in launcher.parent.iterdir()) == ["computemcp-mcp", "mcp-server.py"]
    assert f"{mounts.KIT_TARGET}/{mounts.SOCKET}" in mounts.SERVER_SCRIPT
