"""Exercise the Terok headless provider with a scripted Claude process."""

from __future__ import annotations

import json
import threading

import pytest

from agent_dashboard.testing import agent_text, create_agent, run_turn, wait_until


def start(client, api_key, **fields):
    assert client.put("/api/runtimes/claude-api/settings", json={"api_key": api_key}).is_success
    agent = create_agent(client, runtime="terok", agent_cli="claude-api", **fields)
    response = client.post(f"/api/agents/{agent['id']}/start")
    assert response.status_code == 200, response.text
    return response.json()


def settings_arg(run):
    return json.loads(run["argv"][run["argv"].index("--settings") + 1])


def test_turns_resume_the_same_session(client, fake_claude, api_key, terok):
    agent = start(client, api_key, model="claude-opus-5-5")
    rows = run_turn(client, agent["id"], "hello")
    assert agent_text(rows) == "echo: hello"
    assert rows[-1]["data"]["stop_reason"] == "end_turn"
    assert any(r["kind"] == "usage" and r["data"]["used"] == 115 for r in rows)
    assert agent_text(run_turn(client, agent["id"], "again")) == "echo: again"

    first, second = fake_claude.runs()
    session = first["argv"][first["argv"].index("--session-id") + 1]
    assert second["argv"][second["argv"].index("--resume") + 1] == session
    assert "--session-id" not in second["argv"]
    assert client.get(f"/api/nodes/{agent['id']}").json()["session_id"] == session
    assert first["prompt"] == "hello"
    assert first["argv"][first["argv"].index("--model") + 1] == "claude-opus-5-5"
    assert first["argv"][:5] == [
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--input-format",
    ]
    assert first["argv"][first["argv"].index("--permission-prompt-tool") + 1] == "stdio"
    # The network instructions reach claude as a system prompt, not as a workspace file.
    assert "--append-system-prompt" in first["argv"]


def test_commands_come_from_the_init_line(client, fake_claude, api_key, terok):
    agent = start(client, api_key)
    url = f"/api/agents/{agent['id']}/commands"
    assert client.get(url).json() == []  # named by the first turn
    run_turn(client, agent["id"], "hello")
    assert [c["name"] for c in client.get(url).json()] == ["compact", "review", "my-skill"]


def test_key_stays_out_of_the_agent_environment(client, fake_claude, api_key, terok):
    agent = start(client, api_key)
    run_turn(client, agent["id"], "hi")
    (run,) = fake_claude.runs()
    assert run["env"]["ANTHROPIC_API_KEY"] is None  # neither ours nor the dashboard's own
    assert api_key not in json.dumps(run["argv"])
    settings = settings_arg(run)
    assert "TEROK_PROVIDER_ANTHROPICAPI_TOKEN" in settings["apiKeyHelper"]
    # Only these settings: nothing of the ~/.claude terok shares (PLAN.md 9.8).
    assert run["argv"][run["argv"].index("--setting-sources") + 1] == ""
    assert run["env"]["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert run["env"]["AGENT_NET_DIR"] == "/home/dev/.terok/network"
    assert run["env"]["PATH"].startswith(run["env"]["AGENT_DASHBOARD_BIN"])


def test_tools_subagents_and_denials(client, fake_claude, api_key, terok):
    agent = start(client, api_key)
    rows = run_turn(client, agent["id"], "tools")
    kinds = [r["kind"] for r in rows]
    assert {"agent_thought", "tool_call", "tool_update"} <= set(kinds)
    call = next(r for r in rows if r["kind"] == "tool_call")
    assert call["data"]["title"] == "Bash: ls -la"

    run_turn(client, agent["id"], "task")
    (sub,) = client.get("/api/subagents", params={"agent": agent["id"]}).json()
    assert sub["title"] == "Find files"
    sub_rows = client.get(f"/api/subagents/{sub['id']}/transcript").json()
    assert "found one" in agent_text(sub_rows)

    rows = run_turn(client, agent["id"], "deny")
    errors = [r["data"]["message"] for r in rows if r["kind"] == "error"]
    assert any("Claude denied permission for: Bash" in e for e in errors)


@pytest.mark.parametrize(("choice", "answer"), [("allow", "allow"), ("reject", "deny")])
def test_tool_permission_round_trip(client, fake_claude, api_key, terok, choice, answer):
    agent = start(client, api_key)
    url = f"/api/agents/{agent['id']}"
    result: dict = {}
    thread = threading.Thread(
        target=lambda: result.update(rows=run_turn(client, agent["id"], "approve", timeout=15))
    )
    thread.start()
    wait_until(lambda: client.get(f"{url}/status").json()["state"] == "waiting", timeout=5)
    pending = client.get(f"{url}/status").json()["pending_permissions"]
    assert pending[0]["id"] == "permission-1"
    assert pending[0]["input"] == {"command": "ls -la"}
    assert (
        client.post(
            f"{url}/permission", json={"request_id": "permission-1", "choice": choice}
        ).status_code
        == 204
    )
    thread.join(15)
    assert agent_text(result["rows"]) == f"echo: {answer}"
    assert client.get(f"{url}/status").json()["pending_permissions"] == []


def test_plan_mode_lasts_until_the_plan_is_approved(client, fake_claude, api_key, terok):
    """Each turn is a new ``claude`` process: plan mode is passed to every turn until the user
    approves the plan (``ExitPlanMode``); then the agent's usual mode follows."""
    agent = start(client, api_key, options={"plan_mode": True})
    url = f"/api/agents/{agent['id']}"
    assert agent_text(run_turn(client, agent["id"], "hello")) == "echo: hello"
    result: dict = {}
    thread = threading.Thread(
        target=lambda: result.update(rows=run_turn(client, agent["id"], "plan", timeout=15))
    )
    thread.start()
    wait_until(lambda: client.get(f"{url}/status").json()["state"] == "waiting", timeout=5)
    client.post(f"{url}/permission", json={"request_id": "permission-1", "choice": "allow"})
    thread.join(15)
    run_turn(client, agent["id"], "go")

    modes = [run["argv"][run["argv"].index("--permission-mode") + 1] for run in fake_claude.runs()]
    assert modes == ["plan", "plan", "acceptEdits"]


def test_crash_fails_the_turn_with_the_log(client, fake_claude, api_key, terok):
    agent = start(client, api_key)
    rows = run_turn(client, agent["id"], "crash")
    assert rows[-1]["data"]["stop_reason"] == "error"
    (error,) = [r["data"]["message"] for r in rows if r["kind"] == "error"]
    assert "exited with code 3" in error and "boom" in error
    # Claude reported the session before it crashed: the next turn resumes it.
    assert agent_text(run_turn(client, agent["id"], "ok")) == "echo: ok"
    assert "--resume" in fake_claude.runs()[-1]["argv"]


def test_cancel_stops_the_process(client, fake_claude, api_key, terok):
    agent = start(client, api_key)
    result: dict = {}
    thread = threading.Thread(
        target=lambda: result.update(rows=run_turn(client, agent["id"], "sleep", timeout=20))
    )
    thread.start()
    wait_until(
        lambda: any(
            r["kind"] == "agent_text"
            for r in client.get(f"/api/agents/{agent['id']}/transcript").json()
        ),
        timeout=10,
    )
    assert client.post(f"/api/agents/{agent['id']}/cancel").status_code == 204
    thread.join(20)
    assert result["rows"][-1]["data"]["stop_reason"] == "cancelled"
    # The session exists (init was seen), so the next turn resumes it.
    run_turn(client, agent["id"], "after")
    assert "--resume" in fake_claude.runs()[-1]["argv"]


def test_start_without_vault_route_fails(client, fake_claude, terok):
    agent = create_agent(client, runtime="terok", agent_cli="claude-api")
    response = client.post(f"/api/agents/{agent['id']}/start")
    assert response.status_code == 409
    assert "no Claude API vault route" in response.text
    assert fake_claude.runs() == []
