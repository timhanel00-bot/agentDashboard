"""The computeMCP client kit for terok tasks (PLAN.md 7.2, WP-E2). No imports from the app: the
terok runtime uses it while provisioning.

A task reaches the gateway through computeMCP's stdio MCP server (``compute_mcp.mcp_server``).
The dashboard builds an offline wheelhouse of computeMCP once on the host and mounts it, with a
small launcher, read-only at ``/opt/agentdash-compute``. The launcher installs the wheels into a
venv in the agent's home at first use (``python3 -m venv --without-pip``, pip from the
wheelhouse, no network) and then runs the MCP server on stdio.

A project with the bridge switch on gets that one mount and Terok Shield's reserved host grant
``localhost:<gateway port>``. Both apply only to containers created afterwards. terok 0.9 writes
the grant down but never opens the port, so the way to the gateway is a socket in the mounted kit
(``relay.py``); ``SERVER_SCRIPT`` gives it to computeMCP as a port inside the container.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

KIT_TARGET = "/opt/agentdash-compute"
LAUNCHER = f"{KIT_TARGET}/bin/computemcp-mcp"
# The gateway's socket in the kit; the dashboard listens there (``relay.py``).
SOCKET = "gateway.sock"
# Mounts of the replaced terok-slurm-bridge: removed when the switch is applied again.
LEGACY_TARGETS = frozenset(
    {
        "/run/compute-link",
        "/opt/terok-slurm-bridge/bridge",
        "/opt/terok-slurm-bridge/scripts",
        "/opt/terok-slurm-bridge/examples",
        "/opt/terok-slurm-bridge/wheelhouse",
        "/opt/terok-slurm-bridge/requirements.lock",
        "/etc/profile.d/zz-terok-safe-compute.sh",
        "/usr/local/bin/ensure-bridges.sh",
    }
)
# Every target the bridge mounts at: turning the bridge off removes exactly these.
TARGETS = frozenset({KIT_TARGET}) | LEGACY_TARGETS

LAUNCHER_SCRIPT = r"""#!/usr/bin/env bash
# computeMCP MCP server for an agentDashboard task. Written by the dashboard; do not edit.
# stdout belongs to MCP: everything else goes to stderr.
set -euo pipefail
kit=/opt/agentdash-compute
venv="${XDG_DATA_HOME:-$HOME/.local/share}/agentdash-compute/venv"
mkdir -p "$(dirname "$venv")"
exec 9>"$venv.lock"
flock 9
if [[ ! -x "$venv/bin/python" ]]; then
    python3 -m venv --without-pip "$venv" >&2
fi
if ! cmp -s "$kit/wheelhouse/STAMP" "$venv/.agentdash-stamp" 2>/dev/null; then
    pip_wheels=("$kit"/wheelhouse/pip-*.whl)
    PYTHONPATH="${pip_wheels[0]}" PIP_CACHE_DIR="$venv/pip-cache" \
        "$venv/bin/python" -B -m pip install --quiet --no-compile --only-binary=:all: \
        --no-index --find-links "$kit/wheelhouse" --upgrade computeMCP-gateway >&2
    cp "$kit/wheelhouse/STAMP" "$venv/.agentdash-stamp"
fi
exec 9>&-
exec "$venv/bin/python" -B "$kit/bin/mcp-server.py"
"""

SERVER_SCRIPT = r'''"""computeMCP's MCP server, with the gateway socket as a port of the container.
Written by the dashboard; do not edit."""
import os
import runpy
import socket
import sys
import threading

SOCKET = "/opt/agentdash-compute/gateway.sock"


def copy(source, target):
    try:
        while data := source.recv(65536):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        for end in (source, target):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def pass_on(client):
    gateway = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with client, gateway:
        try:
            gateway.connect(SOCKET)
        except OSError as exc:
            print(f"the dashboard does not answer at {SOCKET}: {exc}", file=sys.stderr)
            return
        back = threading.Thread(target=copy, args=(gateway, client), daemon=True)
        back.start()
        copy(client, gateway)
        back.join()


def accept(server):
    while True:
        client, _ = server.accept()
        threading.Thread(target=pass_on, args=(client,), daemon=True).start()


if not os.environ.get("COMPUTEMCP_GATEWAY"):
    server = socket.create_server(("127.0.0.1", 0))
    os.environ["COMPUTEMCP_GATEWAY"] = f"http://127.0.0.1:{server.getsockname()[1]}"
    threading.Thread(target=accept, args=(server,), daemon=True).start()
runpy.run_module("compute_mcp.mcp_server", run_name="__main__", alter_sys=True)
'''


# What the kit and the gateway are built from when ``AGENT_DASHBOARD_COMPUTEMCP_SRC`` is not set:
# computeMCP is not on PyPI, so a pip requirement pinned to the tested commit. This is the branch
# integration/environments-and-route-keys of timhanel00-bot/computeMCP: version 0.2.0 with the
# open pull requests #30 (several environments per target) and #31, #32 and #33 (which SSH agent
# keys are offered to route hosts and containers) of psychocoderHPC-bot/computeMCP on top. The
# branch must be rebuilt and the ref must follow when one of them is amended, and the pin goes
# back to psychocoderHPC-bot/computeMCP once all are merged.
COMPUTEMCP_REF = "7239f513da4733e95e0f4496785dedcbd5992903"
DEFAULT_SOURCE = f"git+https://github.com/timhanel00-bot/computeMCP@{COMPUTEMCP_REF}"


def source_spec() -> str:
    """The computeMCP the kit is built from: a checkout path or a pip requirement."""
    return os.environ.get("AGENT_DASHBOARD_COMPUTEMCP_SRC") or DEFAULT_SOURCE


def _resolve_source(source: Path | str) -> str:
    """A checkout path (must hold ``pyproject.toml``) or a pip requirement, as pip takes it."""
    text = str(source)
    if isinstance(source, Path) or text.startswith(("/", "~", ".")):
        path = Path(text).expanduser()
        if not (path / "pyproject.toml").is_file():
            raise FileNotFoundError(
                f"no computeMCP checkout at {path} (set AGENT_DASHBOARD_COMPUTEMCP_SRC to a "
                "checkout or a pip requirement)"
            )
        return str(path)
    return text


def kit_dir(state_dir: Path) -> Path:
    return state_dir / "compute-kit"


def kit_ready(kit: Path) -> bool:
    return (kit / "bin" / "computemcp-mcp").is_file() and (kit / "wheelhouse" / "STAMP").is_file()


def build_kit(kit: Path, source: Path | str | None = None, python: str | None = None) -> Path:
    """Build (or rebuild) the kit from ``source`` (default ``source_spec()``). Needs the
    network once, for the wheels. Raises ``FileNotFoundError`` for a missing checkout and
    ``RuntimeError`` when pip fails."""
    spec = _resolve_source(source if source is not None else source_spec())
    wheels = kit / "wheelhouse"
    wheels.mkdir(parents=True, exist_ok=True)
    python = python or sys.executable
    for args in (
        ["wheel", "--wheel-dir", str(wheels), spec],
        ["download", "--dest", str(wheels), "--only-binary=:all:", "pip"],
    ):
        done = subprocess.run(
            [python, "-m", "pip", "--disable-pip-version-check", *args],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if done.returncode:
            raise RuntimeError(f"pip {args[0]} failed: {done.stderr.strip()[-600:]}")
    names = sorted(p.name for p in wheels.glob("*.whl"))
    (wheels / "STAMP").write_text(hashlib.sha256("\n".join(names).encode()).hexdigest() + "\n")
    write_scripts(kit)
    return kit


def write_scripts(kit: Path) -> None:
    """The kit's own programs, also into a kit an older dashboard built. Replaced in one step:
    a container may be starting one right now."""
    folder = kit / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text, mode in (
        ("mcp-server.py", SERVER_SCRIPT, 0o644),
        ("computemcp-mcp", LAUNCHER_SCRIPT, 0o755),
    ):
        path = folder / name
        if path.is_file() and path.read_text() == text:
            continue
        new = folder / f".{name}.new"
        new.write_text(text)
        new.chmod(mode)
        new.replace(path)


def volume_specs(kit: Path) -> list[str]:
    """``source:target:ro,z`` for the kit. Raises ``FileNotFoundError`` when it is not built
    (podman refuses to create a container with a missing source)."""
    if not kit_ready(kit):
        raise FileNotFoundError(f"the computeMCP client kit is not built at {kit}")
    return [f"{kit}:{KIT_TARGET}:ro,z"]


def podman_args(specs: list[str]) -> list[str]:
    args: list[str] = []
    for spec in specs:
        args += ["--volume", spec]
    return args


def shield_grant(port: int) -> str:
    """Terok Shield's reserved host-service grant for the gateway port."""
    return f"localhost:{port}"
