from agent_dashboard.runtime.claude_api.stream import StreamMapper, result_text, tool_title


def kinds(events):
    return [(e.kind, e.data.get("event", {}).get("kind")) for e in events]


def test_text_thinking_tools_and_usage():
    mapper = StreamMapper()
    assert mapper.feed({"type": "system", "subtype": "init", "session_id": "s1"}) == []
    events = mapper.feed(
        {
            "type": "assistant",
            "session_id": "s1",
            "message": {
                "content": [
                    {"type": "thinking", "thinking": "hmm"},
                    {"type": "text", "text": "hi"},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}},
                ],
                "usage": {"input_tokens": 3, "cache_read_input_tokens": 7, "output_tokens": 1},
            },
        }
    )
    assert [e.kind for e in events] == ["agent_thought", "agent_text", "tool_call", "usage"]
    assert events[2].data == {
        "id": "t1",
        "title": "Bash: ls",
        "kind": "execute",
        "status": "in_progress",
        "input": {"command": "ls"},
    }
    assert events[3].data == {"used": 11, "size": 200_000}
    (update,) = mapper.feed(
        {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "a", "is_error": True}
                ]
            },
        }
    )
    assert update.data == {"id": "t1", "status": "failed", "output": "a"}
    assert mapper.session_id == "s1"
    assert mapper.stop_reason == "error"  # no result yet
    assert mapper.feed({"type": "result", "subtype": "success", "is_error": False}) == []
    assert mapper.stop_reason == "end_turn"


def test_long_context_model_size():
    mapper = StreamMapper("claude-opus-5-5[1m]")
    (usage,) = mapper.feed(
        {"type": "assistant", "message": {"content": [], "usage": {"input_tokens": 5}}}
    )
    assert usage.data["size"] == 1_000_000


def test_subagent_events():
    mapper = StreamMapper()
    started = mapper.feed(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "task1",
                        "name": "Task",
                        "input": {"description": "Look", "prompt": "p", "subagent_type": "Explore"},
                    }
                ]
            },
        }
    )
    assert [e.kind for e in started] == ["tool_call", "subagent_started"]
    assert started[1].data["subagent"] == "task1"
    assert started[1].data["title"] == "Look"
    assert started[1].data["parent"] is None
    inner = mapper.feed(
        {
            "type": "assistant",
            "parent_tool_use_id": "task1",
            "message": {"content": [{"type": "text", "text": "x"}], "usage": {"input_tokens": 9}},
        }
    )
    # A subagent's usage is not the parent's context.
    assert kinds(inner) == [("subagent_event", "agent_text")]
    assert inner[0].data["subagent"] == "task1"
    done = mapper.feed(
        {
            "type": "user",
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": "task1", "content": "ok"}]
            },
        }
    )
    assert [e.kind for e in done] == ["tool_update", "subagent_finished"]
    assert done[1].data["status"] == "finished"
    assert done[1].data["result"] == "ok"


def test_unfinished_subagent_fails_at_result():
    mapper = StreamMapper()
    mapper.feed(
        {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "id": "a", "name": "Agent", "input": {}}]},
        }
    )
    events = mapper.feed({"type": "result", "subtype": "success", "is_error": False})
    assert [e.kind for e in events] == ["subagent_finished"]
    assert events[0].data["status"] == "failed"


def test_errors_and_denials():
    mapper = StreamMapper()
    events = mapper.feed(
        {
            "type": "result",
            "subtype": "error_max_turns",
            "is_error": True,
            "permission_denials": [
                {"tool_name": "Bash"},
                {"tool_name": "Bash"},
                {"tool_name": "X"},
            ],
        }
    )
    assert [e.kind for e in events] == ["error", "error"]
    assert "error_max_turns" in events[0].data["message"]
    assert "Bash, X" in events[1].data["message"]
    assert mapper.stop_reason == "max_turns"


def test_helpers():
    assert tool_title("Read", {"file_path": "/a/b"}) == "Read: /a/b"
    assert tool_title("Mystery", {}) == "Mystery"
    assert tool_title("Bash", {"command": "x" * 200}).endswith("…")
    assert result_text([{"type": "text", "text": "a"}, {"type": "image"}]) == "a"
    assert result_text(None) == ""
    assert result_text("y" * 30_000).endswith("[... output shortened]")
