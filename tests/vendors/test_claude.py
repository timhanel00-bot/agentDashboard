"""Claude Code over ACP (``terok-claude-acp`` → claude-agent-acp 0.110.0), against its recorded
setup answers."""

from __future__ import annotations

from vendor_support import COMPUTE_SERVER, agent, drain, recording, text_of

PROVIDER = "claude"


async def open_claude(runtime, cli, **fields):
    cli.recording = recording("claude")
    return await runtime.open_session(agent(PROVIDER, **fields), None)


async def test_launch_contract(runtime, cli):
    session = await open_claude(runtime, cli)
    try:
        ((container, wrapper, env, args),) = cli.acp
        assert wrapper == "terok-claude-acp" and args == ()
        assert env["AGENT_NET_DIR"] and env["AGENT_DASHBOARD_BIN"]
        assert env["TEROK_UNRESTRICTED"] == "0"
        assert "OPENCODE_PERMISSION" not in env
        assert session.native_compact is True
    finally:
        await session.close()


async def test_recorded_setup_is_understood(runtime, cli):
    """The adapter's real initialize and session/new answers parse, including its unstable
    ``_auth/status_update`` notifications and the steering capability in ``_meta``."""
    session = await open_claude(runtime, cli)
    try:
        assert session.session_id == "97a85ab1-5859-469d-ab72-3fd3e102057e"
        assert session.agent_info.name == "@agentclientprotocol/claude-agent-acp"
        assert session.can_steer is True
        report = session.model_report()
        assert {m.id for m in report.models} == {"opus", "fable", "sonnet", "haiku"}
        assert {e.id for e in report.efforts} >= {"low", "medium", "high", "max"}
        assert report.current_model == "default"
    finally:
        await session.close()


async def test_model_and_effort_go_with_session_new(runtime, cli):
    """claude-agent-acp takes ``configOptions`` on ``session/new`` (sessionCapabilities.options):
    no extra round trip, and the session reports what the adapter applied."""
    session = await open_claude(runtime, cli, model="opus", effort="high")
    try:
        (new,) = cli.requests("session/new")
        assert new["configOptions"] == [
            {"configId": "model", "value": "opus"},
            {"configId": "effort", "value": "high"},
        ]
        assert not cli.requests("session/set_config_option")
        report = session.model_report()
        assert (report.current_model, report.current_effort) == ("opus", "high")
    finally:
        await session.close()


async def test_unrestricted_switches_the_mode_to_bypass(runtime, cli):
    """The recorded adapter starts in ``auto``; an unrestricted agent must end in
    ``bypassPermissions`` (set through the ``mode`` config option)."""
    session = await open_claude(runtime, cli, unrestricted=True)
    try:
        assert cli.acp[0][2]["TEROK_UNRESTRICTED"] == "1"
        assert {
            "sessionId": session.session_id,
            "configId": "mode",
            "value": "bypassPermissions",
        } in (cli.requests("session/set_config_option"))
    finally:
        await session.close()


async def test_restricted_agent_keeps_the_adapter_mode(runtime, cli):
    session = await open_claude(runtime, cli)
    try:
        assert not [r for r in cli.requests("session/set_config_option") if r["configId"] == "mode"]
    finally:
        await session.close()


async def test_compute_servers_reach_session_new(runtime, cli, with_compute_server):
    session = await open_claude(runtime, cli)
    try:
        (new,) = cli.requests("session/new")
        assert new["cwd"] == "/workspace"
        (server,) = new["mcpServers"]
        assert server["name"] == COMPUTE_SERVER["name"]
        assert server["command"] == COMPUTE_SERVER["command"]
        assert {e["name"]: e["value"] for e in server["env"]} == COMPUTE_SERVER["env"]
        # No CLAUDE.md, user MCP servers or skills of the shared ~/.claude (PLAN.md 9.8).
        assert new["_meta"]["claudeCode"]["options"]["settingSources"] == []
    finally:
        await session.close()


async def test_prompt_round_trip(runtime, cli):
    session = await open_claude(runtime, cli)
    try:
        assert await session.prompt("hello") == "end_turn"
        assert text_of(drain(session)) == "echo: hello"
    finally:
        await session.close()


async def test_resume_uses_the_stored_session(runtime, cli):
    cli.recording = recording("claude")
    session = await runtime.open_session(agent(PROVIDER), "97a85ab1-5859-469d-ab72-3fd3e102057e")
    try:
        assert session.resumed
        (resumed,) = cli.requests("session/resume") or cli.requests("session/load")
        assert resumed["_meta"]["claudeCode"]["options"]["settingSources"] == []
        assert not cli.requests("session/new")
    finally:
        await session.close()
