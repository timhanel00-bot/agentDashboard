from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from agent_dashboard.runtime.fake import FakeRuntime
from agent_dashboard.runtime.providers import Providers
from agent_dashboard.runtime.terok.runtime import TerokRuntime

FAKE = Path(__file__).with_name("fake_claude.py")
KEY = "sk-ant-api03-" + "x" * 40 + "WXYZ"


class FakeClaude:
    def __init__(self, root: Path) -> None:
        self.log = root / "runs.jsonl"
        self.state = root / "sessions"
        self.command = root / "claude"

    def runs(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def api_key() -> str:
    return KEY


@pytest.fixture
def fake_claude(tmp_path, monkeypatch) -> FakeClaude:
    """An executable ``claude`` that runs ``fake_claude.py``; set as the runtime's command."""
    fake = FakeClaude(tmp_path / "fake-claude")
    fake.command.parent.mkdir()
    fake.command.write_text(f'#!/bin/sh\nexec {sys.executable} {FAKE} "$@"\n')
    os.chmod(fake.command, 0o755)
    podman = fake.command.with_name("podman")
    podman.write_text(
        "#!/bin/sh\n"
        '[ "$1 $2 $3 $4" = "exec -i -w /workspace" ] || exit 99\n'
        "shift 4\n"
        'while [ "$1" = "-e" ]; do export "$2"; shift 2; done\n'
        '[ "$1" = "test-terok-container" ] || exit 99\n'
        'shift\nexec "$@"\n'
    )
    podman.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake.command.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv(
        "TEROK_PROVIDER_ANTHROPICAPI_BASE_ANTHROPIC_MESSAGES", "http://localhost:9419"
    )
    monkeypatch.setenv("TEROK_PROVIDER_ANTHROPICAPI_TOKEN", "test-task-vault-token")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(fake.log))
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(fake.state))
    # The dashboard's own key must never reach the agent.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dashboard-own-key")
    return fake


@pytest.fixture
def terok(app, fake_claude, monkeypatch):
    from agent_dashboard.runtime.claude_api import feature

    class FakeCli:
        podman = str(fake_claude.command.with_name("podman"))
        key_set = False

        async def call(self, operation, action, project, *, input_data=None):
            assert operation == "claude-api-key"
            if action == "put":
                assert isinstance(input_data, bytes)
                assert input_data in (b"", KEY.encode())
                self.key_set = bool(input_data)
            return {"key_set": self.key_set}

        async def exec(self, container, argv, *, user):
            assert container == "test-terok-container" and user == "dev"
            return (0 if self.key_set else 1, b"", b"")

    class TestTerok(FakeRuntime):
        name = "terok"
        open_session = TerokRuntime.open_session
        on_headless_session_id = None
        cli = FakeCli()

        def _require_cli(self):
            return self.cli

        def _state(self, agent):
            return {"container": "test-terok-container", "instructions": "test instructions"}

        def _ensure_mailbox(self, state):
            pass

    services = app.state.services
    runtime = TestTerok(services.config)
    runtime.providers = Providers(services.config.config_dir / "providers.json")
    services.runtimes.register(runtime)
    monkeypatch.setattr(feature, "_runtime", lambda _: runtime)
    return runtime
