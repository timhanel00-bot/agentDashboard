"""Live smoke test against real terok, opt-in: ``AGENT_DASHBOARD_LIVE=1``.

Uses only the dedicated project ``agent-dashboard-test`` (PLAN.md 12) and deletes its task.
Spends a few agent tokens: two one-word prompts.
"""

from __future__ import annotations

import os
import time

import pytest

from agent_dashboard.config import load_config
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.runtime.terok.cli import TerokCli, find_terok_python
from agent_dashboard.runtime.terok.runtime import TerokRuntime

PROJECT = "agent-dashboard-test"

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENT_DASHBOARD_LIVE") != "1", reason="live terok test (AGENT_DASHBOARD_LIVE=1)"
)


def log(*parts: object) -> None:
    print(f"[live {time.strftime('%H:%M:%S')}]", *parts, flush=True)


async def turn(session, text: str) -> tuple[str, str, list[str]]:
    stop = await session.prompt(text)
    kinds, chunks = [], []
    while not session._events.empty():
        event = session._events.get_nowait()
        if event is None:
            break
        kinds.append(event.kind)
        if event.kind == "agent_text":
            chunks.append(event.data["text"])
        elif event.kind == "error":
            log("error event:", event.data)
    return stop, "".join(chunks), kinds


async def test_live_terok_roundtrip(monkeypatch):
    monkeypatch.delenv("TEROK_PYTHON", raising=False)
    python = find_terok_python()
    assert python, "terok is not installed"
    runtime = TerokRuntime(
        load_config(), TerokCli(python), on_progress=lambda _a, line: log("terok:", line[:160])
    )
    projects = await runtime.refresh_projects(force=True)
    assert PROJECT in projects, f"create the terok project {PROJECT} first"
    agent = AgentNode(
        id=f"live{int(time.time()) % 100000}",
        name="live smoke",
        runtime="terok",
        runtime_options={"project": PROJECT},
        unrestricted=True,
    )
    agent.runtime_ref = await runtime.create(agent)
    log("created", agent.runtime_ref)
    try:
        await runtime.start(agent)
        log("status", await runtime.status(agent))
        await runtime.install_instructions(agent, "Live smoke test of agentDashboard.")

        session = await runtime.open_session(agent, resume=None)
        log("session", session.session_id, "commands", session.commands)
        stop, text, kinds = await turn(session, "Reply with the single word pong.")
        log("turn 1:", stop, repr(text), kinds)
        assert stop == "end_turn" and "pong" in text.lower()
        session_id = session.session_id
        await session.close()

        await runtime.stop(agent)
        log("stopped:", await runtime.status(agent))
        await runtime.start(agent)
        await runtime.install_instructions(agent, "Live smoke test of agentDashboard.")
        session = await runtime.open_session(agent, resume=session_id)
        log("resumed:", session.resumed, session.session_id)
        assert session.resumed and session.session_id == session_id
        stop, text, kinds = await turn(
            session, "Which single word did you reply with before? Answer with that word only."
        )
        log("turn 2:", stop, repr(text), kinds)
        assert "pong" in text.lower()
        await session.close()
    finally:
        try:
            await runtime.stop(agent)
        finally:
            await runtime.delete(agent)
            log("deleted:", await runtime.status(agent))
