"""The ACP subagent mapping (``runtime/terok/subagents.py``) against recordings.

``fixtures/subagents/*.jsonl`` are recordings in the format ``tools/probe_subagents.py`` writes.
The ones there now are hand-written from the claude-agent-acp 0.110.0 source (each says which
fields it rests on in its ``note`` line); a real capture dropped into that folder is checked by
``test_every_recording_is_consistent`` without further changes.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from acp import schema

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.terok import subagents as subagents_module
from agent_dashboard.runtime.terok.recording import load, replay
from agent_dashboard.runtime.terok.session import TerokSession
from agent_dashboard.runtime.terok.subagents import SubagentTracker

FIXTURES = Path(__file__).with_name("fixtures") / "subagents"
RECORDINGS = sorted(FIXTURES.glob("*.jsonl"))
FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")


def run(name: str):
    return replay(load(FIXTURES / name))


def parent_texts(events):
    return [e.data["text"] for e in events if e.kind == "agent_text"]


def sub_events(events, ref, kind=None):
    return [
        e.data["event"]
        for e in events
        if e.kind == "subagent_event"
        and e.data["subagent"] == ref
        and (kind is None or e.data["event"]["kind"] == kind)
    ]


def final(events):
    """ref -> (status, error, result) of the last ``subagent_finished``."""
    out = {}
    for e in events:
        if e.kind == "subagent_finished":
            out[e.data["subagent"]] = (e.data["status"], e.data["error"], e.data["result"])
    return out


def started(events):
    """ref -> the merged fields of its ``subagent_started`` events."""
    out: dict[str, dict] = {}
    for e in events:
        if e.kind == "subagent_started":
            merged = out.setdefault(e.data["subagent"], {})
            merged.update({k: v for k, v in e.data.items() if v not in (None, "", False)})
    return out


@pytest.mark.parametrize("path", RECORDINGS, ids=[p.stem for p in RECORDINGS])
def test_every_recording_is_consistent(path):
    """Structural checks that hold for any recording, hand-written or captured live."""
    result = replay(load(path))
    seen: set[str] = set()
    for event in result.events:
        if event.kind == "subagent_started":
            seen.add(event.data["subagent"])
            parent = event.data["parent"]
            assert parent is None or parent in seen, "a nested subagent names a known parent"
        elif event.kind in ("subagent_event", "subagent_finished"):
            assert event.data["subagent"] in seen, "no subagent activity before its start"
        if event.kind == "subagent_event":
            inner = SessionEvent.model_validate(event.data["event"])
            assert not inner.kind.startswith("subagent_")
    # Nothing sent under a child session id is shown as the agent's own.
    children = {e.data["subagent"] for e in result.events if e.kind == "subagent_started"}
    assert not (children & set(result.roots))


def test_subagent_mode_scenario():
    events = run("native_scenario.jsonl").events
    assert parent_texts(events) == [
        "Launching agents.",
        "The foreground agent is done; the background ones still run.",
    ]
    info = started(events)
    assert set(info) == {"child-a", "child-b", "child-c", "child-f"}
    assert info["child-c"]["parent"] == "child-a"
    assert info["child-a"]["title"] == "Count files"
    assert info["child-a"]["description"] == "general-purpose"
    assert info["child-a"]["tool_call"] == "toolu_A"
    assert info["child-a"]["can_cancel"] is True
    assert info["child-a"]["address"] == "child-a"
    assert info["child-c"]["prompt"] == "List /workspace."
    ends = final(events)
    assert ends["child-c"] == ("finished", None, "There are 3 files.")
    assert ends["child-f"] == ("finished", None, "done")
    assert ends["child-b"][:2] == ("failed", "Bash failed")
    assert ends["child-a"][0] == "finished"
    [request] = sub_events(events, "child-c", "permission_request")
    assert request["data"]["title"] == "ls /workspace"
    assert [e["data"]["text"] for e in sub_events(events, "child-a", "agent_text")] == [
        "I will delegate.",
        "Done: 3 files.",
    ]
    prompt = sub_events(events, "child-c", "user_message")[0]["data"]
    assert prompt == {"text": "List /workspace.", "source": "parent"}


def test_legacy_scenario():
    events = run("legacy_scenario.jsonl").events
    # The agent's own text and its own Agent calls stay the agent's; nothing of a subagent does.
    assert parent_texts(events) == ["Launching agents.", "Waiting for the background agents."]
    own_tools = [e.data["id"] for e in events if e.kind == "tool_call"]
    assert own_tools == ["toolu_A", "toolu_B", "toolu_F"]
    info = started(events)
    assert set(info) == {"toolu_A", "toolu_B", "toolu_C", "toolu_F"}
    assert info["toolu_C"]["parent"] == "toolu_A"
    assert info["toolu_A"]["background"] is True and info["toolu_A"]["address"] == "a123"
    assert info["toolu_A"]["prompt"].startswith("Count the files")
    assert info["toolu_C"]["description"] == "Explore"
    assert [e["data"]["id"] for e in sub_events(events, "toolu_A", "tool_call")] == ["toolu_C"]
    [request] = sub_events(events, "toolu_C", "permission_request")
    assert request["data"]["tool_call"] == "toolu_c1"
    ends = final(events)
    assert ends["toolu_C"] == ("finished", None, "There are 3 files.")
    assert ends["toolu_F"] == ("finished", None, "done")
    # Background ones have no end event: they end with the parent's prompt.
    assert ends["toolu_A"][0] == ends["toolu_B"][0] == "finished"
    last = [e.kind for e in events][-2:]
    assert last == ["subagent_finished", "subagent_finished"]


def test_legacy_background_fails_with_a_cancelled_parent_turn():
    lines = load(FIXTURES / "legacy_scenario.jsonl")
    lines[-1]["msg"]["result"]["stopReason"] = "cancelled"
    ends = final(replay(lines).events)
    assert ends["toolu_A"][0] == "failed" and "cancelled" in ends["toolu_A"][1]


def test_unknown_and_missing_fields_keep_the_parent_stream():
    result = run("tolerance.jsonl")
    assert parent_texts(result.events) == ["before", "after"]
    assert len(result.skipped) == 2  # the AIR form and the update without a session id
    ends = final(result.events)
    assert ends["child-x"][0] == "failed"
    assert [e["data"]["text"] for e in sub_events(result.events, "child-x", "agent_text")] == [
        "x works"
    ]


def test_a_failure_in_the_mapping_falls_back_to_the_parent(monkeypatch):
    tracker = SubagentTracker()
    tracker.root = "root"

    def boom(*_):
        raise RuntimeError("mapping bug")

    monkeypatch.setattr(tracker, "_route", boom)
    update = schema.AgentMessageChunk(
        session_update="agent_message_chunk",
        content=schema.TextContentBlock(type="text", text="still here"),
    )
    [event] = tracker.route("root", update)
    assert event.data == {"text": "still here"}
    assert tracker.route("child", update) == []


def test_legacy_launch_is_not_guessed_once_subagent_mode_spoke():
    tracker = SubagentTracker()
    tracker.root = "r"
    note = schema.SessionNotification.model_validate
    tracker.route(
        "r",
        note(
            {
                "sessionId": "r",
                "update": {
                    "sessionUpdate": "subagent_update",
                    "sessionId": "c1",
                    "state": {"state": "running"},
                },
            }
        ).update,
    )
    launch = {
        "sessionUpdate": "tool_call",
        "toolCallId": "t9",
        "title": "x",
        "rawInput": {"description": "x"},
        "_meta": {"claudeCode": {"toolName": "Agent"}},
    }
    done = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "t9",
        "status": "completed",
        "content": [{"type": "session", "sessionId": "c1"}],
        "_meta": {"claudeCode": {"toolName": "Agent", "toolResponse": {"status": "completed"}}},
    }
    events = tracker.route("r", note({"sessionId": "r", "update": launch}).update)
    events += tracker.route("r", note({"sessionId": "r", "update": done}).update)
    assert not [e for e in events if e.kind.startswith("subagent_")]
    assert tracker.by_tool["t9"] == "c1"


def test_constants_name_the_agent_tools():
    assert subagents_module.AGENT_TOOLS == {"Agent", "Task"}


# ---------------------------------------------------------------- through the ACP stack


async def _session(tmp_path, **kwargs) -> TerokSession:
    import sys

    session = TerokSession([sys.executable, str(FAKE_AGENT), str(tmp_path)], **kwargs)
    return await session.start(None)


async def _collect(session: TerokSession, until, timeout=10.0) -> list[SessionEvent]:
    events: list[SessionEvent] = []

    async def read():
        async for event in session.events():
            events.append(event)
            if until(events):
                return

    await asyncio.wait_for(read(), timeout)
    return events


async def test_session_asks_for_subagent_mode(tmp_path):
    session = await _session(tmp_path)
    try:
        assert session.can_steer
        await session.prompt("caps")
        text = await _collect(session, lambda ev: any(e.kind == "agent_text" for e in ev))
        caps = json.loads(text[-1].data["text"].removeprefix("caps: "))
        assert caps.get("subagents") == {}
    finally:
        await session.close()
    legacy = await _session(tmp_path, subagents=False)
    try:
        await legacy.prompt("caps")
        text = await _collect(legacy, lambda ev: any(e.kind == "agent_text" for e in ev))
        assert "subagents" not in json.loads(text[-1].data["text"].removeprefix("caps: "))
    finally:
        await legacy.close()


async def test_replayed_subagent_mode_through_the_acp_stack(tmp_path):
    """The recording goes over a real ACP connection: parsing, session routing, permission
    requests of a child session, the parent's prompt returning first, and cancelling a child."""
    session = await _session(tmp_path)
    try:
        turn = asyncio.ensure_future(session.prompt(f"replay {FIXTURES / 'native_scenario.jsonl'}"))

        def asked(ev):
            return any(
                e.kind == "subagent_event" and e.data["event"]["kind"] == "permission_request"
                for e in ev
            )

        events = await _collect(session, asked)
        request = [e for e in events if e.kind == "subagent_event"][-1].data["event"]["data"]
        assert [e for e in events if e.kind == "subagent_event"][-1].data["subagent"] == "child-c"
        assert session.pending_subagent_permissions() == {request["id"]: "child-c"}
        await session.respond_permission(request["id"], "allow")
        assert await turn == "end_turn"
        events += await _collect(
            session,
            lambda ev: any(
                e.kind == "subagent_finished" and e.data["subagent"] == "child-a" for e in ev
            ),
        )
        assert parent_texts(events) == [
            "Launching agents.",
            "The foreground agent is done; the background ones still run.",
        ]
        assert final(events)["child-b"][:2] == ("failed", "Bash failed")
        assert await session.cancel_subagent("child-a") is True
        assert await session.cancel_subagent("unknown") is False
        await asyncio.sleep(0.1)
        assert "child-a" in json.loads((tmp_path / "cancels.json").read_text())
    finally:
        await session.close()


async def test_replayed_legacy_mode_through_the_acp_stack(tmp_path):
    session = await _session(tmp_path, subagents=False)
    try:
        turn = asyncio.ensure_future(session.prompt(f"replay {FIXTURES / 'legacy_scenario.jsonl'}"))
        events = await _collect(
            session,
            lambda ev: any(
                e.kind == "subagent_event" and e.data["event"]["kind"] == "permission_request"
                for e in ev
            ),
        )
        request = [e for e in events if e.kind == "subagent_event"][-1]
        assert request.data["subagent"] == "toolu_C"
        await session.respond_permission(request.data["event"]["data"]["id"], "allow")
        assert await turn == "end_turn"
        events += await _collect(session, lambda ev: len(final(events + ev)) == 4)
        assert set(final(events)) == {"toolu_A", "toolu_B", "toolu_C", "toolu_F"}
        assert await session.cancel_subagent("toolu_A") is False  # no direct stop in legacy mode
    finally:
        await session.close()


async def test_tolerance_through_the_acp_stack(tmp_path):
    session = await _session(tmp_path)
    try:
        assert await session.prompt(f"replay {FIXTURES / 'tolerance.jsonl'}") == "end_turn"
        events = await _collect(session, lambda ev: "after" in parent_texts(ev))
        assert parent_texts(events) == ["before", "after"]
    finally:
        await session.close()


async def test_steering_into_a_running_turn(tmp_path):
    session = await _session(tmp_path)
    try:
        assert await session.steer("hello") is False  # no turn runs
        turn = asyncio.ensure_future(session.prompt("sleep 2"))
        await asyncio.sleep(0.2)
        assert await session.steer("relay this") is True
        await session.cancel()
        await turn
        steered = json.loads((tmp_path / "steered.json").read_text())
        assert steered[0]["prompt"] == [{"type": "text", "text": "relay this"}]
        assert steered[0]["_meta"] == {"steering": {"idleBehavior": "promptRequired"}}
    finally:
        await session.close()
