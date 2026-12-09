"""The computeMCP client kit for terok tasks (PLAN.md 7.2, WP-E2). No imports from the app: the
terok runtime uses it while provisioning.

A task reaches the gateway through computeMCP's stdio MCP server (``compute_mcp.mcp_server``).
The dashboard builds an offline wheelhouse of computeMCP once on the host and mounts it, with a
small launcher, read-only at ``/opt/agentdash-compute``. The launcher installs the wheels into a
venv in the agent's home at first use (``python3 -m venv --without-pip``, pip from the
wheelhouse, no network) and then runs the MCP server on stdio.

A project with the bridge switch on gets that one mount and Terok Shield's reserved host grant
``localhost:<gateway port>`` (a plain allow for ``host.containers.internal`` does not open a
host port). Both apply only to containers created afterwards.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

KIT_TARGET = "/opt/agentdash-compute"
LAUNCHER = f"{KIT_TARGET}/bin/computemcp-mcp"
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
exec "$venv/bin/python" -B -m compute_mcp.mcp_server
"""


# What the kit is built from when ``AGENT_DASHBOARD_COMPUTEMCP_SRC`` is not set: computeMCP is
# not on PyPI, so a pip requirement pinned to the tested commit (0.2.0, feature/multi-job-slurm).
COMPUTEMCP_REF = "23713eac276e335bba89dc87d209079f8cb758a0"
DEFAULT_SOURCE = f"git+https://github.com/psychocoderHPC-bot/computeMCP@{COMPUTEMCP_REF}"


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
    launcher = kit / "bin" / "computemcp-mcp"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(LAUNCHER_SCRIPT)
    launcher.chmod(0o755)
    return kit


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
