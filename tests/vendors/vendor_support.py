"""Helpers of the vendor contract tests (claude, claude-api, codex, opencode).

Each vendor runs through the production ``TerokRuntime.open_session`` (the launch decisions:
wrapper, environment, permission mode, MCP servers) into a replay of what its real adapter or
CLI sent, recorded by ``tools/probe_vendors.py`` and the commands in ``fixtures/README.md``.
Only the container is missing: ``acp_argv`` and ``podman`` are replaced, nothing else.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.runtime.providers import Providers
from agent_dashboard.runtime.terok.runtime import TerokRuntime

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures"
CONTAINER = "vendor-test-container"


def recording(name: str) -> Path:
    return FIXTURES / f"{name}.jsonl"


class VendorCli:
    """``TerokCli`` without a container: ACP wrappers become the replay agent, ``podman``
    a script that runs the rest of its command line on the host."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.podman = str(root / "podman")
        self.acp: list[tuple[str, str, dict[str, str], tuple[str, ...]]] = []
        self.replay_flags: list[str] = []
        self.recording: Path | None = None
        self.vault_route = True
        self.log = root / "acp.jsonl"

    def acp_argv(self, container: str, wrapper: str, env: dict[str, str], *args: str) -> list:
        self.acp.append((container, wrapper, env, args))
        assert self.recording is not None, "set cli.recording before opening a session"
        return [sys.executable, str(HERE / "replay_agent.py"), str(self.recording),
                str(self.log), *self.replay_flags]  # fmt: skip

    async def exec(self, container: str, argv: list[str], *, user: str, **_: Any):
        assert container == CONTAINER and user == "dev"
        return (0 if self.vault_route else 1), b"", b""

    def received(self) -> list[dict[str, Any]]:
        """What the dashboard sent the agent, in order."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def requests(self, method: str) -> list[dict[str, Any]]:
        return [m["params"] for m in self.received() if m.get("method") == method]


class VendorRuntime(FakeRuntime):
    """The production session start of ``TerokRuntime`` on a fake task."""

    name = "terok"
    open_session = TerokRuntime.open_session
    on_headless_session_id = None

    def __init__(self, config, cli: VendorCli) -> None:
        super().__init__(config)
        self.cli = cli
        self.providers = Providers(config.config_dir / "providers.json")
        self.mcp_servers_of = None

    def _require_cli(self):
        return self.cli

    def _state(self, agent):
        return {"container": CONTAINER, "instructions": "network instructions"}

    def _ensure_mailbox(self, state):
        pass


def agent(provider: str, **fields: Any) -> AgentNode:
    fields.setdefault("id", f"{provider}-agent")
    return AgentNode(name=f"{provider} worker", runtime="terok", agent_cli=provider, **fields)


def drain(session) -> list[SessionEvent]:
    events = []
    while not session._events.empty():
        event = session._events.get_nowait()
        if event is None:
            break
        events.append(event)
    return events


def text_of(events: list[SessionEvent]) -> str:
    return "".join(e.data["text"] for e in events if e.kind == "agent_text")


def claude_runs(cli: VendorCli) -> list[dict[str, Any]]:
    log = cli.root / "claude.jsonl"
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


COMPUTE_SERVER = {
    "name": "compute-hal",
    "command": "/opt/agentdash-compute/bin/computemcp-mcp",
    "args": [],
    "env": {"COMPUTEMCP_GATEWAY": "http://host.containers.internal:2222", "COMPUTEMCP_TOKEN": "t"},
}
