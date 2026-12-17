"""Plan mode (``AgentOptions.plan_mode``) against the recorded adapters: each start selects the
option that offers ``plan``, leaving it returns to what was there before, and a CLI without
plan mode does not start."""

from __future__ import annotations

import pytest
from vendor_support import agent, recording

from agent_dashboard.domain.graph import AgentOptions
from agent_dashboard.runtime import RuntimeFailure


async def open_with_plan(runtime, cli, provider, flags=(), **fields):
    cli.recording = recording(provider)
    cli.replay_flags = list(flags)
    return await runtime.open_session(
        agent(provider, options=AgentOptions(plan_mode=True), **fields), None
    )


def sets(cli) -> list[tuple[str, str]]:
    return [(r["configId"], r["value"]) for r in cli.requests("session/set_config_option")]


async def test_claude_starts_in_plan_and_leaves_to_the_adapter_mode(runtime, cli):
    session = await open_with_plan(runtime, cli, "claude")
    try:
        assert sets(cli) == [("mode", "plan")]
        assert await session.set_plan(False)
        assert sets(cli)[-1] == ("mode", "auto")  # the recorded adapter's mode
    finally:
        await session.close()


async def test_unrestricted_claude_plans_first_and_then_bypasses(runtime, cli):
    session = await open_with_plan(runtime, cli, "claude", unrestricted=True)
    try:
        assert sets(cli) == [("mode", "bypassPermissions"), ("mode", "plan")]
        assert await session.set_plan(False)
        assert sets(cli)[-1] == ("mode", "bypassPermissions")
        assert await session.set_plan(True)
        assert sets(cli)[-1] == ("mode", "plan")
    finally:
        await session.close()


async def test_opencode_uses_its_plan_agent(runtime, cli):
    session = await open_with_plan(runtime, cli, "opencode")
    try:
        assert sets(cli) == [("mode", "plan")]
        assert await session.set_plan(False)
        assert sets(cli)[-1] == ("mode", "build")
    finally:
        await session.close()


async def test_codex_uses_its_collaboration_mode_not_the_approval_mode(runtime, cli):
    session = await open_with_plan(runtime, cli, "codex", ("--codex-authed", "--codex-plan"))
    try:
        assert sets(cli) == [("collaboration_mode", "plan")]
        assert await session.set_plan(False)
        assert sets(cli)[-1] == ("collaboration_mode", "default")
    finally:
        await session.close()


async def test_cli_without_plan_mode_does_not_start(runtime, cli):
    """codex-acp 0.16 has no collaboration mode: never run an agent meant to plan without it."""
    with pytest.raises(RuntimeFailure, match="offers no plan mode"):
        await open_with_plan(runtime, cli, "codex", ("--codex-authed",))


async def test_without_plan_mode_nothing_is_switched(runtime, cli):
    cli.recording = recording("opencode")
    session = await runtime.open_session(agent("opencode"), None)
    try:
        assert not [s for s in sets(cli) if s[0] == "mode"]
        assert await session.set_plan(False)  # not in plan mode: nothing to leave
    finally:
        await session.close()
