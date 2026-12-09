"""Claude API: headless ``claude --print`` with stream-json, billed to an API key through the
task's vault route. The failure cases replay what the real CLI printed (fixtures/README.md)."""

from __future__ import annotations

import json
import uuid

import pytest
from vendor_support import COMPUTE_SERVER, agent, claude_runs, drain, recording, text_of

from agent_dashboard.runtime import RuntimeFailure

PROVIDER = "claude-api"


async def open_api(runtime, resume=None, **fields):
    return await runtime.open_session(agent(PROVIDER, **fields), resume)


async def test_launch_contract(runtime, cli):
    session = await open_api(runtime, model="claude-opus-5-5")
    assert await session.prompt("hello") == "end_turn"
    assert text_of(drain(session)) == "echo: hello"
    ((run),) = claude_runs(cli)
    argv = run["argv"]
    assert argv[:7] == [
        "--print", "--output-format", "stream-json", "--verbose",
        "--input-format", "stream-json", "--permission-prompts",
    ]  # fmt: skip
    assert argv[argv.index("--permission-prompt-tool") + 1] == "stdio"
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    uuid.UUID(argv[argv.index("--session-id") + 1])
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert "TEROK_PROVIDER_ANTHROPICAPI_TOKEN" in settings["apiKeyHelper"]
    assert "--mcp-config" not in argv
    # The vault route is the only way out; the dashboard's own credentials never reach claude.
    assert run["env"] == {
        "ANTHROPIC_BASE_URL": "http://localhost:9419",
        "ANTHROPIC_API_KEY": None,
        "ANTHROPIC_AUTH_TOKEN": None,
        "CLAUDE_CODE_OAUTH_TOKEN": None,
    }


async def test_unrestricted_and_compute_servers(runtime, cli, with_compute_server):
    session = await open_api(runtime, unrestricted=True)
    await session.prompt("hi")
    ((run),) = claude_runs(cli)
    argv = run["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    config = json.loads(argv[argv.index("--mcp-config") + 1])
    assert config["mcpServers"][COMPUTE_SERVER["name"]]["command"] == COMPUTE_SERVER["command"]


async def test_second_turn_resumes_the_session(runtime, cli):
    session = await open_api(runtime)
    await session.prompt("one")
    await session.prompt("two")
    first, second = claude_runs(cli)
    sid = first["argv"][first["argv"].index("--session-id") + 1]
    assert second["argv"][second["argv"].index("--resume") + 1] == sid
    assert "--session-id" not in second["argv"]


async def test_stored_non_uuid_session_starts_anew(runtime, cli):
    """An ACP session id stored before the agent switched to the API is not a CLI session."""
    session = await open_api(runtime, resume="ses_from_opencode")
    await session.prompt("hi")
    ((run),) = claude_runs(cli)
    assert "--resume" not in run["argv"] and "--session-id" in run["argv"]


async def test_without_a_vault_route_the_start_explains(runtime, cli):
    cli.vault_route = False
    with pytest.raises(RuntimeFailure, match="no Claude API vault route"):
        await open_api(runtime)
    assert claude_runs(cli) == []


async def test_bad_key_fails_the_turn_with_the_api_message(runtime, cli, monkeypatch):
    """Recorded: an invalid key gives ``subtype: success`` with ``is_error`` and HTTP 401."""
    monkeypatch.setenv("VENDOR_CLAUDE_STREAM", str(recording("claude-api-badkey")))
    monkeypatch.setenv("VENDOR_CLAUDE_EXIT", "1")
    session = await open_api(runtime)
    assert await session.prompt("hi") == "error"
    errors = [e.data["message"] for e in drain(session) if e.kind == "error"]
    assert any("Invalid API key" in m for m in errors)


async def test_unreachable_api_is_visible_while_it_retries(runtime, cli, monkeypatch):
    """Recorded without network (the ENOTFOUND case): claude only prints ``api_retry`` lines
    for minutes. They become notices, and a process that ends without a result fails the turn
    instead of leaving it open."""
    monkeypatch.setenv("VENDOR_CLAUDE_STREAM", str(recording("claude-api-offline")))
    monkeypatch.setenv("VENDOR_CLAUDE_EXIT", "1")
    session = await open_api(runtime)
    with pytest.raises(RuntimeFailure, match="before finishing the turn"):
        await session.prompt("hi")
    notes = [e.data["message"] for e in drain(session) if e.kind == "error"]
    assert notes and all("Claude API not reachable" in n for n in notes)
    assert "retry 1 of 10" in notes[0] and "network, DNS or firewall" in notes[0]
    assert len(notes) < 9  # thinned out, not one per retry
