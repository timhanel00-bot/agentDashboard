"""ACP translation (hand-built messages) and TerokSession against a scripted ACP agent process."""

from __future__ import annotations

import asyncio

import pytest
from acp import schema

from agent_dashboard.runtime import RuntimeFailure
from agent_dashboard.runtime.terok.acp_events import pick_option, translate_update
from agent_dashboard.runtime.terok.session import TerokSession


def text_block(text):
    return schema.TextContentBlock(type="text", text=text)


# ---------------------------------------------------------------- translation


def test_text_thought_usage():
    [event] = translate_update(
        schema.AgentMessageChunk(session_update="agent_message_chunk", content=text_block("hi"))
    )
    assert (event.kind, event.data) == ("agent_text", {"text": "hi"})
    [event] = translate_update(
        schema.AgentThoughtChunk(session_update="agent_thought_chunk", content=text_block("hm"))
    )
    assert (event.kind, event.data) == ("agent_thought", {"text": "hm"})
    [event] = translate_update(
        schema.UsageUpdate(session_update="usage_update", used=1200, size=200000)
    )
    assert (event.kind, event.data) == ("usage", {"used": 1200, "size": 200000})


def test_tool_call_and_update():
    [call] = translate_update(
        schema.ToolCallStart(
            session_update="tool_call",
            tool_call_id="tc1",
            title="Run ls",
            kind="execute",
            status="pending",
            raw_input={"command": "ls"},
        )
    )
    assert call.kind == "tool_call"
    assert call.data == {
        "id": "tc1",
        "title": "Run ls",
        "kind": "execute",
        "status": "pending",
        "input": {"command": "ls"},
    }
    [update] = translate_update(
        schema.ToolCallProgress(
            session_update="tool_call_update",
            tool_call_id="tc1",
            status="completed",
            content=[schema.ContentToolCallContent(type="content", content=text_block("a\nb"))],
        )
    )
    assert update.kind == "tool_update"
    assert update.data == {"id": "tc1", "status": "completed", "output": "a\nb"}


def test_tool_update_from_wire_json():
    """The same shape as a recorded claude-agent-acp ``tool_call_update`` notification."""
    wire = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "toolu_01",
        "status": "completed",
        "rawOutput": "pong",
        "content": [{"type": "diff", "path": "/workspace/a.txt", "oldText": "", "newText": "x"}],
    }
    update = schema.ToolCallProgress.model_validate(wire)
    [event] = translate_update(update)
    assert event.data["output"] == "edit /workspace/a.txt"


def test_plan_compaction_notice_and_ignored():
    [plan] = translate_update(
        schema.AgentPlanUpdate(
            session_update="plan",
            entries=[schema.PlanEntry(content="step", priority="high", status="pending")],
        )
    )
    assert plan.kind == "agent_thought" and "[pending] step" in plan.data["text"]
    [start] = translate_update(
        schema.SessionUpdateCompactionUpdate(
            session_update="compaction_update", compaction_id="c", status="in_progress"
        )
    )
    assert start.kind == "tool_call" and start.data["title"] == "Compacting context"
    [done] = translate_update(
        schema.SessionUpdateCompactionUpdate(
            session_update="compaction_update",
            compaction_id="c",
            status="completed",
            summary=[text_block("sum")],
        )
    )
    assert done.kind == "tool_update" and done.data["output"] == "sum"
    [error] = translate_update(
        schema.SessionUpdateNotice(
            session_update="notice", severity="error", title="Rate limited", description="wait"
        )
    )
    assert error.kind == "error" and error.data["message"] == "Rate limited: wait"
    assert (
        translate_update(
            schema.SessionUpdateNotice(session_update="notice", severity="info", title="x")
        )
        == []
    )
    assert (
        translate_update(
            schema.UserMessageChunk(session_update="user_message_chunk", content=text_block("u"))
        )
        == []
    )


def test_pick_option():
    options = [
        schema.PermissionOption(option_id="a1", name="Allow", kind="allow_once"),
        schema.PermissionOption(option_id="a2", name="Always", kind="allow_always"),
        schema.PermissionOption(option_id="r1", name="Reject", kind="reject_once"),
    ]
    assert pick_option(options, "a2") == "a2"
    assert pick_option(options, "allow") == "a1"
    assert pick_option(options, "allow_always") == "a2"
    assert pick_option(options, "reject") == "r1"
    assert pick_option(options, "maybe") is None


# ---------------------------------------------------------------- session over a real pipe


async def open_session(fake_terok, resume=None, *flags, native_compact=None):
    fake_terok.agent_flags = list(flags)
    argv = fake_terok.acp_argv("c", "terok-claude-acp", {})
    return await TerokSession(argv, native_compact=native_compact).start(resume)


async def collect(session, until_kind="agent_text", timeout=5.0):
    events = []

    async def run():
        async for event in session.events():
            events.append(event)
            if event.kind == until_kind:
                return

    await asyncio.wait_for(run(), timeout)
    return events


async def drain(session):
    events = []
    while not session._events.empty():
        event = session._events.get_nowait()
        if event is not None:
            events.append(event)
    return events


async def test_prompt_streams_events(fake_terok):
    session = await open_session(fake_terok)
    try:
        assert session.session_id
        stop = await session.prompt("think pondering\ntool ls\nhello")
        assert stop == "end_turn"
        events = await drain(session)
        kinds = [e.kind for e in events]
        assert kinds == ["agent_thought", "tool_call", "tool_update", "agent_text", "usage"]
        assert events[3].data["text"] == "echo: hello"
        assert events[2].data == {"id": "t1", "status": "completed", "output": "done"}
    finally:
        await session.close()


async def test_permission_round_trip(fake_terok):
    session = await open_session(fake_terok)
    try:
        turn = asyncio.ensure_future(session.prompt("permission Edit file"))
        [request] = await collect(session, until_kind="permission_request")
        assert request.data["title"] == "Edit file"
        assert [o["id"] for o in request.data["options"]] == ["yes", "no"]
        with pytest.raises(RuntimeFailure):
            await session.respond_permission(request.data["id"], "bogus")
        await session.respond_permission(request.data["id"], "allow")
        assert await turn == "end_turn"
        text = [e for e in await drain(session) if e.kind == "agent_text"]
        assert text[0].data["text"] == "permission yes"
    finally:
        await session.close()


async def test_cancel_pending_permission_and_sleep(fake_terok):
    session = await open_session(fake_terok)
    try:
        turn = asyncio.ensure_future(session.prompt("sleep 10"))
        await asyncio.sleep(0.2)
        await session.cancel()
        assert await asyncio.wait_for(turn, 5) == "cancelled"
        turn = asyncio.ensure_future(session.prompt("permission X"))
        await collect(session, until_kind="permission_request")
        await session.cancel()
        assert await asyncio.wait_for(turn, 5) == "end_turn"
        text = [e for e in await drain(session) if e.kind == "agent_text"]
        assert text[0].data["text"] == "permission cancelled"
    finally:
        await session.close()


@pytest.mark.parametrize("flags", [(), ("--no-resume",)])
async def test_resume_after_restart(fake_terok, flags):
    """``session/resume`` when offered, else ``session/load`` with the replay muted."""
    first = await open_session(fake_terok, None, *flags)
    await first.prompt("remember banana")
    session_id = first.session_id
    await first.close()

    second = await open_session(fake_terok, session_id, *flags)
    try:
        assert second.resumed and second.session_id == session_id
        assert await drain(second) == []  # no replayed history in the event stream
        await second.prompt("history")
        text = [e for e in await drain(second) if e.kind == "agent_text"]
        assert "remember banana" in text[0].data["text"]
    finally:
        await second.close()


async def test_resume_unknown_session_starts_new(fake_terok):
    session = await open_session(fake_terok, "no-such-session")
    try:
        assert not session.resumed and session.session_id != "no-such-session"
        [error] = await drain(session)
        assert error.kind == "error" and "could not resume" in error.data["message"]
    finally:
        await session.close()


async def test_announced_commands_keep_description_and_hint(fake_terok):
    session = await open_session(fake_terok)
    try:
        await asyncio.sleep(0.1)  # available_commands_update arrives after session/new
        assert [(c.name, c.description, c.hint) for c in session.slash_commands()] == [
            ("compact", "Compact the conversation", None),
            ("review", "Review changes", "branch or commit"),
        ]
    finally:
        await session.close()


async def test_native_compact(fake_terok):
    session = await open_session(fake_terok)
    try:
        await asyncio.sleep(0.1)  # available_commands_update arrives after session/new
        assert session.native_compact
        await session.prompt("one")
        await drain(session)
        await session.compact()
        kinds = [e.kind for e in await drain(session)]
        assert kinds == ["tool_call", "tool_update", "usage"]
    finally:
        await session.close()


async def test_fallback_compact_hands_over_to_new_session(fake_terok):
    session = await open_session(fake_terok, native_compact=False)
    try:
        await asyncio.sleep(0.1)
        assert "compact" in session.commands and not session.native_compact
        old = session.session_id
        await session.prompt("work")
        await session.compact()
        assert session.session_id != old
        await session.prompt("history")
        text = [e for e in await drain(session) if e.kind == "agent_text"][-1]
        assert "Hand-over summary" in text.data["text"]
        assert "echo: Your context is about to be reset" in text.data["text"]
    finally:
        await session.close()


async def test_close_ends_events_and_refuses_prompts(fake_terok):
    session = await open_session(fake_terok)
    process = session.process
    await session.close()
    assert [e async for e in session.events()] == []
    assert process.returncode is not None
    with pytest.raises(RuntimeFailure):
        await session.prompt("x")


async def test_agent_process_death_fails_the_turn(fake_terok):
    session = await open_session(fake_terok)
    try:
        turn = asyncio.ensure_future(session.prompt("sleep 10"))
        await asyncio.sleep(0.2)
        session.process.kill()
        with pytest.raises(RuntimeFailure, match="exited"):
            await asyncio.wait_for(turn, 5)
    finally:
        await session.close()


async def test_spawn_failure_is_runtime_failure():
    with pytest.raises(RuntimeFailure, match="failed to start"):
        await TerokSession(["/nonexistent/terok-claude-acp"]).start(None)


async def test_a_wrapper_that_stops_at_once_says_why(tmp_path):
    log = tmp_path / "agent.acp.log"
    log.write_text("an older start\n")
    script = "echo 'Missing BLABLADOR_API_KEY. Set it in the environment' >&2; exit 1"
    with pytest.raises(RuntimeFailure, match="It said: Missing BLABLADOR_API_KEY") as caught:
        await TerokSession(["sh", "-c", script], stderr_log=log).start(None)
    assert "older start" not in str(caught.value)


async def test_abandoned_turn_is_cancelled_at_the_agent(fake_terok):
    """Finding 12: when a caller gives up on a turn (the compaction timeout cancels
    ``prompt``), the ACP request must be cancelled at the agent and have ended before the
    next prompt goes out; otherwise ``/compact`` keeps running under the next turn."""
    session = await open_session(fake_terok)
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(session.prompt("sleep 1.5"), 0.3)
        await asyncio.sleep(1.6)  # long enough for an uncancelled sleep to finish
        await session.prompt("history")
        text = [e for e in await drain(session) if e.kind == "agent_text"][-1]
        assert "sleep 1.5" not in text.data["text"]  # the abandoned turn never completed
    finally:
        await session.close()


def test_unknown_notifications_log_no_traceback(caplog):
    import logging

    import acp

    from agent_dashboard.runtime.terok import session  # noqa: F401 - installs the filter

    logger = logging.getLogger("acp.connection")
    with caplog.at_level(logging.DEBUG):
        try:
            raise acp.RequestError.method_not_found("quota/status_update")
        except acp.RequestError as exc:
            logger.exception(
                "Unhandled error while handling notification method=%s",
                "quota/status_update",
                exc_info=exc,
            )
        try:
            raise ValueError("a real failure")
        except ValueError as exc:
            logger.exception("Unhandled error while handling notification method=x", exc_info=exc)
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.exc_info[1].args for r in errors] == [("a real failure",)]
    assert any("ignoring unknown ACP notification" in r.getMessage() for r in caplog.records)
