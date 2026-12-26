"""Launch headless Claude using a Terok task's API-only vault route."""

import json
import os
from pathlib import Path

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.claude_api.session import Launch

# Podman inherits the task's environment. Keep the token expansion inside the
# container, and accept only a loopback vault route rather than an exposed key.
CHECK_ROUTE = """
command -v claude >/dev/null || exit 1
case "${TEROK_PROVIDER_ANTHROPICAPI_BASE_ANTHROPIC_MESSAGES:-}" in
    http://localhost:*|http://127.0.0.1:*|https://localhost:*|https://127.0.0.1:*) ;;
    *) exit 1 ;;
esac
test -n "${TEROK_PROVIDER_ANTHROPICAPI_TOKEN:-}" || exit 1
"""

LAUNCH = (
    CHECK_ROUTE
    + """
unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_UNIX_SOCKET
export ANTHROPIC_BASE_URL="$TEROK_PROVIDER_ANTHROPICAPI_BASE_ANTHROPIC_MESSAGES"
exec "$@"
"""
)

# What keeps a Claude agent to its own work although terok shares one ~/.claude among all
# tasks (PLAN.md 9.8): no auto memory (keyed by /workspace, so shared by every project) and,
# through ``CLAUDE_SESSION_META``, no user or project settings: no CLAUDE.md, no MCP servers or
# skills of other work. Instructions come the vendor-neutral way, ``instructions.md``.
CLAUDE_ISOLATION_ENV = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
CLAUDE_SESSION_META = {"claudeCode": {"options": {"settingSources": []}}}

KEY_HELPER = """printf '%s' "$TEROK_PROVIDER_ANTHROPICAPI_TOKEN" """


def headless_launch(
    agent: AgentNode,
    *,
    podman: str,
    container: str,
    workspace: str,
    mailbox: str,
    shared_bin: str,
    instructions: str | None,
    model: str | None,
    session_id: str,
    resume: bool,
    mcp_servers: list[dict] | None = None,
    plan: bool = False,
    programs: str = "",
) -> Launch:
    """``mcp_servers``: stdio servers (``name``, ``command``, ``args``, ``env``), passed with
    ``--mcp-config`` (the compute bridge's servers, PLAN.md 7.2)."""
    settings = {"apiKeyHelper": KEY_HELPER.strip()}
    mode = "plan" if plan else "bypassPermissions" if agent.unrestricted else "acceptEdits"
    claude = [
        "claude",
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--input-format",
        "stream-json",
        "--permission-prompts",
        "host",
        "--permission-prompt-tool",
        "stdio",
        "--permission-mode",
        mode,
        "--settings",
        json.dumps(settings),
        # Only the settings given here: no CLAUDE.md, MCP servers or skills of ~/.claude.
        "--setting-sources",
        "",
        "--add-dir",
        mailbox,
        "--resume" if resume else "--session-id",
        session_id,
    ]
    if model:
        claude += ["--model", model]
    if instructions:
        claude += ["--append-system-prompt", instructions]
    if mcp_servers:
        config = {
            "mcpServers": {
                s["name"]: {
                    "type": "stdio",
                    "command": s["command"],
                    "args": list(s.get("args") or []),
                    "env": dict(s.get("env") or {}),
                }
                for s in mcp_servers
            }
        }
        claude += ["--mcp-config", json.dumps(config)]
    argv = [
        podman,
        "exec",
        "-i",
        "-w",
        workspace,
        "-e",
        f"AGENT_NET_DIR={mailbox}",
        "-e",
        f"AGENT_DASHBOARD_BIN={shared_bin}",
        *(("-e", f"AGENT_DASHBOARD_PROGRAMS={programs}") if programs else ()),
        *(a for k, v in CLAUDE_ISOLATION_ENV.items() for a in ("-e", f"{k}={v}")),
        container,
        "sh",
        "-c",
        'export PATH="$AGENT_DASHBOARD_BIN:${AGENT_DASHBOARD_PROGRAMS:-/nonexistent}:$PATH"\n'
        + LAUNCH,
        "claude-api",
        *claude,
    ]
    return Launch(argv=argv, env=dict(os.environ), cwd=Path.home())
