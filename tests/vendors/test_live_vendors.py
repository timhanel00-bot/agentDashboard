"""The real adapters of a task image through the dashboard's ACP client, opt-in:
``AGENT_DASHBOARD_VENDOR_IMAGE=<terok task image>`` (``AGENT_DASHBOARD_VENDOR_NETWORK=1`` for
codex, whose adapter npx fetches at every start). A throwaway container per vendor, no prompt:
no tokens are spent. Catches adapter upgrades that break the contract the recordings pin."""

from __future__ import annotations

import os
import shutil

import pytest

from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.runtime.terok.session import TerokSession

IMAGE = os.environ.get("AGENT_DASHBOARD_VENDOR_IMAGE", "")
NETWORK = os.environ.get("AGENT_DASHBOARD_VENDOR_NETWORK") == "1"

pytestmark = pytest.mark.skipif(
    not IMAGE or not shutil.which("podman"),
    reason="live vendor check (AGENT_DASHBOARD_VENDOR_IMAGE=<image>)",
)


def argv(command: list[str], network: bool = False) -> list[str]:
    net = "slirp4netns" if network else "none"
    return ["podman", "run", "--rm", "-i", "--network", net, "-w", "/workspace",
            "--entrypoint", command[0], IMAGE, *command[1:]]  # fmt: skip


async def start(command: list[str], network: bool = False, **kwargs) -> TerokSession:
    session = TerokSession(argv(command, network), cwd="/workspace", **kwargs)
    return await session.start(None)


async def test_claude_agent_acp():
    session = await start(["terok-claude-acp"], model="sonnet", effort="high")
    try:
        report = session.model_report()
        assert report is not None and report.current_model == "sonnet"
        assert report.current_effort == "high"
        assert session.can_steer
    finally:
        await session.close()


async def test_opencode():
    session = await start(["opencode", "acp"])
    try:
        report = session.model_report()
        assert report is not None and report.models and not report.efforts
    finally:
        await session.close()


@pytest.mark.skipif(
    not NETWORK, reason="codex-acp is fetched by npx (AGENT_DASHBOARD_VENDOR_NETWORK=1)"
)
async def test_codex_acp_without_login():
    with pytest.raises(RuntimeFailure, match="Authentication required"):
        await start(["terok-codex-acp"], network=True)
