"""Fixtures of the vendor contract tests; the helpers are in ``vendor_support.py``."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from vendor_support import (  # noqa: E402
    COMPUTE_SERVER,
    CONTAINER,
    HERE,
    VendorCli,
    VendorRuntime,
)

from agent_dashboard.config import load_config  # noqa: E402


@pytest.fixture
def cli(tmp_path, dashboard_home, monkeypatch) -> VendorCli:
    root = tmp_path / "vendor"
    root.mkdir()
    cli = VendorCli(root)
    podman = Path(cli.podman)
    podman.write_text(
        "#!/bin/sh\n"
        '[ "$1 $2 $3 $4" = "exec -i -w /workspace" ] || exit 99\n'
        "shift 4\n"
        'while [ "$1" = "-e" ]; do export "$2"; shift 2; done\n'
        f'[ "$1" = "{CONTAINER}" ] || exit 99\n'
        'shift\nexec "$@"\n'
    )
    podman.chmod(0o755)
    claude = root / "bin" / "claude"
    claude.parent.mkdir()
    claude.write_text(f'#!/bin/sh\nexec {sys.executable} {HERE / "replay_claude.py"} "$@"\n')
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", str(claude.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("VENDOR_CLAUDE_LOG", str(root / "claude.jsonl"))
    monkeypatch.delenv("VENDOR_CLAUDE_STREAM", raising=False)
    monkeypatch.delenv("VENDOR_CLAUDE_EXIT", raising=False)
    # The task's vault route, as terok sets it in the container.
    monkeypatch.setenv(
        "TEROK_PROVIDER_ANTHROPICAPI_BASE_ANTHROPIC_MESSAGES", "http://localhost:9419"
    )
    monkeypatch.setenv("TEROK_PROVIDER_ANTHROPICAPI_TOKEN", "task-vault-token")
    # Keys of the dashboard's own environment must never reach an agent.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dashboard-own-key")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "dashboard-own-oauth")
    return cli


@pytest.fixture
def runtime(cli) -> VendorRuntime:
    return VendorRuntime(load_config(), cli)


@pytest.fixture
def with_compute_server(runtime):
    async def servers(_agent):
        return [COMPUTE_SERVER]

    runtime.mcp_servers_of = servers
    return COMPUTE_SERVER
