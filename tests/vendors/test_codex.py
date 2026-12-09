"""Codex over ACP (``terok-codex-acp`` → ``npx @zed-industries/codex-acp`` 0.16.0), against its
recorded setup answers. The adapter is fetched by npx at every start and needs a login before
``session/new``; both are the usual ways it fails."""

from __future__ import annotations

import pytest
from vendor_support import COMPUTE_SERVER, agent, drain, recording, text_of

from agent_dashboard.runtime import RuntimeFailure

PROVIDER = "codex"


async def open_codex(runtime, cli, flags=("--codex-authed",), **fields):
    cli.recording = recording("codex")
    cli.replay_flags = list(flags)
    return await runtime.open_session(agent(PROVIDER, **fields), None)


async def test_launch_contract(runtime, cli):
    session = await open_codex(runtime, cli, unrestricted=True)
    try:
        ((_, wrapper, env, args),) = cli.acp
        assert wrapper == "terok-codex-acp" and args == ()
        # Unrestricted is the wrapper's business (approval_policy=never); no Claude mode.
        assert env["TEROK_UNRESTRICTED"] == "1"
        assert not [r for r in cli.requests("session/set_config_option") if r["configId"] == "mode"]
        # The Terok Codex proxy has no native compact endpoint.
        assert session.native_compact is False
    finally:
        await session.close()


async def test_not_logged_in_fails_the_start_with_the_reason(runtime, cli):
    """The real answer of codex-acp without a login: the start fails and says why."""
    with pytest.raises(RuntimeFailure, match="Authentication required"):
        await open_codex(runtime, cli, flags=())


async def test_adapter_that_exits_silently_fails_the_start(runtime, cli):
    """``npx @zed-industries/codex-acp`` without network (or a blocked npm registry) exits
    without a byte: the start fails at once instead of hanging."""
    with pytest.raises(RuntimeFailure, match="ACP session failed to start"):
        await open_codex(runtime, cli, flags=("--silent-exit",))


async def test_recorded_initialize_is_understood(runtime, cli):
    session = await open_codex(runtime, cli)
    try:
        assert session.agent_info.name == "codex-acp"
        assert session.can_steer is False
    finally:
        await session.close()


async def test_model_and_effort_are_set_after_session_new(runtime, cli):
    """codex-acp takes no ``configOptions`` on ``session/new`` and calls its effort option
    ``reasoning_effort``: both are set with ``session/set_config_option`` afterwards."""
    session = await open_codex(runtime, cli, model="gpt-5", effort="high")
    try:
        (new,) = cli.requests("session/new")
        assert "configOptions" not in new or new["configOptions"] is None
        sets = [(r["configId"], r["value"]) for r in cli.requests("session/set_config_option")]
        assert sets == [("model", "gpt-5"), ("reasoning_effort", "high")]
        report = session.model_report()
        assert (report.current_model, report.current_effort) == ("gpt-5", "high")
        assert {e.id for e in report.efforts} == {"low", "medium", "high"}
    finally:
        await session.close()


async def test_unknown_effort_is_reported_not_sent(runtime, cli):
    session = await open_codex(runtime, cli, effort="max")
    try:
        assert not cli.requests("session/set_config_option")
        notes = [e.data["message"] for e in drain(session) if e.kind == "error"]
        assert any("'max' is not offered" in n for n in notes)
    finally:
        await session.close()


async def test_compute_servers_and_prompt(runtime, cli, with_compute_server):
    session = await open_codex(runtime, cli)
    try:
        (new,) = cli.requests("session/new")
        assert [s["name"] for s in new["mcpServers"]] == [COMPUTE_SERVER["name"]]
        assert await session.prompt("hi") == "end_turn"
        assert text_of(drain(session)) == "echo: hi"
    finally:
        await session.close()


async def test_auth_lost_mid_session_fails_the_turn(runtime, cli):
    session = await open_codex(runtime, cli)
    try:
        with pytest.raises(Exception, match="Authentication required"):
            await session.prompt("auth-error")
    finally:
        await session.close()
