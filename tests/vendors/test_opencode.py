"""OpenCode over ACP (``opencode acp``, 1.19.6), against its recorded setup answers."""

from __future__ import annotations

import json

from vendor_support import COMPUTE_SERVER, agent, drain, recording, text_of

PROVIDER = "opencode"


async def open_opencode(runtime, cli, **fields):
    cli.recording = recording("opencode")
    return await runtime.open_session(agent(PROVIDER, **fields), None)


async def test_launch_contract(runtime, cli):
    session = await open_opencode(runtime, cli)
    try:
        ((_, wrapper, env, args),) = cli.acp
        # OpenCode is started directly, with its ACP subcommand.
        assert (wrapper, args) == ("opencode", ("acp",))
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        assert env["OPENCODE_DISABLE_CLAUDE_CODE"] == "1"  # no CLAUDE.md of other work
        assert config["instructions"] and config["instructions"][0].endswith("instructions.md")
        assert "OPENCODE_PERMISSION" not in env  # restricted: OpenCode asks
        assert not session.native_compact  # only Claude has a native compact
    finally:
        await session.close()


async def test_unrestricted_allows_everything_through_the_environment(runtime, cli):
    session = await open_opencode(runtime, cli, unrestricted=True)
    try:
        env = cli.acp[0][2]
        assert json.loads(env["OPENCODE_PERMISSION"]) == {"*": "allow"}
        # OpenCode's ``mode`` option is build/plan, not a permission mode: never touched.
        assert not [r for r in cli.requests("session/set_config_option") if r["configId"] == "mode"]
    finally:
        await session.close()


async def test_recorded_setup_is_understood(runtime, cli):
    session = await open_opencode(runtime, cli)
    try:
        assert session.session_id == "ses_da530fc9fffeI1lC1Sjc9bAtd7"
        assert session.agent_info.name == "OpenCode"
        report = session.model_report()
        # Model ids carry the provider; OpenCode has no effort option.
        assert report.current_model == "opencode/big-pickle"
        assert all("/" in m.id for m in report.models) and len(report.models) == 12
        assert report.efforts == [] and report.current_effort is None
    finally:
        await session.close()


async def test_model_is_set_after_session_new(runtime, cli):
    session = await open_opencode(runtime, cli, model="opencode/beam-free")
    try:
        sets = [(r["configId"], r["value"]) for r in cli.requests("session/set_config_option")]
        assert sets == [("model", "opencode/beam-free")]
        assert session.model_report().current_model == "opencode/beam-free"
    finally:
        await session.close()


async def test_effort_is_reported_as_not_offered(runtime, cli):
    session = await open_opencode(runtime, cli, effort="high")
    try:
        assert not cli.requests("session/set_config_option")
        notes = [e.data["message"] for e in drain(session) if e.kind == "error"]
        assert any("effort 'high' is not offered" in n for n in notes)
    finally:
        await session.close()


async def test_compute_servers_and_prompt(runtime, cli, with_compute_server):
    session = await open_opencode(runtime, cli)
    try:
        (new,) = cli.requests("session/new")
        assert [s["name"] for s in new["mcpServers"]] == [COMPUTE_SERVER["name"]]
        assert await session.prompt("hi") == "end_turn"
        assert text_of(drain(session)) == "echo: hi"
    finally:
        await session.close()


async def test_resume(runtime, cli):
    cli.recording = recording("opencode")
    session = await runtime.open_session(agent(PROVIDER), "ses_da530fc9fffeI1lC1Sjc9bAtd7")
    try:
        assert session.resumed and not cli.requests("session/new")
    finally:
        await session.close()


async def test_opencode_providers_write_their_config_then_serve_acp(runtime, cli):
    # The recording is OpenCode's own: the provider wrappers run the same ``opencode acp``.
    for provider in ("blablador", "kisski", "openrouter", "opper"):
        cli.recording = recording("opencode")
        cli.acp.clear()
        session = await runtime.open_session(agent(provider, unrestricted=True), None)
        try:
            ((_, wrapper, env, args),) = cli.acp
            assert wrapper == "sh"
            assert args[0] == "-c"
            assert args[1].endswith(f"{provider} --version >&2 && exec {provider}-acp")
            assert f"command -v {provider}-acp" in args[1]
            assert env["OPENCODE_DISABLE_CLAUDE_CODE"] == "1"
            assert json.loads(env["OPENCODE_PERMISSION"]) == {"*": "allow"}
        finally:
            await session.close()
