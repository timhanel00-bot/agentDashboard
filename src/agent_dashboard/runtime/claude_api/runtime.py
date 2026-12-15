"""Launch headless Claude using a Terok task's API-only vault route."""

import json
import os
from pathlib import Path

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.claude_api.session import Launch
from agent_dashboard.runtime.terok.claude_login import CONFIG_DIR as CLAUDE_CONFIG_DIR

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
) -> Launch:
    """``mcp_servers``: stdio servers (``name``, ``command``, ``args``, ``env``), passed with
    ``--mcp-config`` (the compute bridge's servers, PLAN.md 7.2)."""
    settings = {"apiKeyHelper": KEY_HELPER.strip()}
    mode = "bypassPermissions" if agent.unrestricted else "acceptEdits"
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
        # Its own Claude folder, not terok's shared one (terok/claude_login.py); the API key
        # comes through terok's vault, so it needs no login there.
        "-e",
        f"CLAUDE_CONFIG_DIR={CLAUDE_CONFIG_DIR}",
        container,
        "sh",
        "-c",
        'export PATH="$AGENT_DASHBOARD_BIN:$PATH"\n' + LAUNCH,
        "claude-api",
        *claude,
    ]
    return Launch(argv=argv, env=dict(os.environ), cwd=Path.home())
