"""Stands in for ``claude --print --output-format stream-json``; tests run it with the venv's
Python. It appends what it was started with to ``$FAKE_CLAUDE_LOG`` (one JSON line per run)
and answers the prompt from stdin:

``echo`` (any other text)  ``echo: <prompt>``
``tools``                  a Bash tool call and its result
``task``                   a Task subagent that reads a file, then its result
``deny``                   a result with a permission denial
``plan``                   asks to approve its plan (``ExitPlanMode``)
``sleep``                  sleeps until killed (for cancel)
``crash``                  writes ``boom`` to stderr and exits 3 without a result

Sessions are files in ``$FAKE_CLAUDE_STATE``: ``--session-id`` of an existing one fails, as
does ``--resume`` of a missing one, like the real CLI.
"""

import json
import os
import sys
import time
from pathlib import Path


def out(**line):
    print(json.dumps(line), flush=True)


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def main():
    request = json.loads(sys.stdin.readline())
    assert request["type"] == "user"
    prompt = request["message"]["content"][0]["text"]
    state = Path(os.environ["FAKE_CLAUDE_STATE"])
    state.mkdir(parents=True, exist_ok=True)
    with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
        record = {
            "argv": sys.argv[1:],
            "prompt": prompt,
            "cwd": os.getcwd(),
            "env": {
                key: os.environ.get(key)
                for key in (
                    "ANTHROPIC_API_KEY",
                    "AGENT_NET_DIR",
                    "AGENT_DASHBOARD_BIN",
                    "PATH",
                    "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
                )
            },
        }
        log.write(json.dumps(record) + "\n")

    new, resume = arg("--session-id"), arg("--resume")
    session = new or resume
    if new and (state / new).exists():
        print(f"Error: Session ID {new} is already in use.", file=sys.stderr)
        return 1
    if resume and not (state / resume).exists():
        out(
            type="result",
            subtype="error_during_execution",
            is_error=True,
            result=f"No conversation found with session ID: {resume}",
            session_id=resume,
        )
        return 1
    (state / session).touch()

    out(
        type="system",
        subtype="init",
        session_id=session,
        model=arg("--model") or "claude-x",
        slash_commands=["compact", "review", "my-skill"],
    )

    def assistant(*content, parent=None, usage=None):
        message = {"role": "assistant", "content": list(content)}
        if usage:
            message["usage"] = usage
        out(type="assistant", message=message, parent_tool_use_id=parent, session_id=session)

    def tool_result(tool_id, text, parent=None, error=False):
        block = {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": error}
        out(
            type="user",
            message={"role": "user", "content": [block]},
            parent_tool_use_id=parent,
            session_id=session,
        )

    denials = []
    word = prompt.strip()
    if word == "crash":
        print("boom", file=sys.stderr, flush=True)
        return 3
    if word == "sleep":
        assistant({"type": "text", "text": "sleeping"})
        time.sleep(60)
    elif word == "tools":
        assistant(
            {"type": "thinking", "thinking": "let me look"},
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls -la"}},
        )
        tool_result("t1", [{"type": "text", "text": "file.txt"}])
    elif word == "task":
        assistant(
            {
                "type": "tool_use",
                "id": "task1",
                "name": "Task",
                "input": {
                    "description": "Find files",
                    "prompt": "find them",
                    "subagent_type": "Explore",
                },
            }
        )
        assistant(
            {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": "/x"}},
            parent="task1",
        )
        tool_result("r1", "contents", parent="task1")
        assistant({"type": "text", "text": "found one"}, parent="task1")
        tool_result("task1", [{"type": "text", "text": "found one"}])
    elif word in ("approve", "plan"):
        tool_input = {"command": "ls -la"} if word == "approve" else {"plan": "1. do it"}
        out(
            type="control_request",
            request_id="permission-1",
            request={
                "subtype": "can_use_tool",
                "tool_name": "Bash" if word == "approve" else "ExitPlanMode",
                "tool_use_id": "t1",
                "input": tool_input,
            },
        )
        reply = json.loads(sys.stdin.readline())
        assert reply["type"] == "control_response"
        assert reply["response"]["request_id"] == "permission-1"
        decision = reply["response"]["response"]
        if decision["behavior"] == "allow":
            assert decision["updatedInput"] == tool_input
        word = decision["behavior"]
    elif word == "deny":
        denials = [{"tool_name": "Bash", "tool_use_id": "b1", "tool_input": {"command": "rm"}}]
    assistant(
        {"type": "text", "text": f"echo: {word}"},
        usage={"input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": 5},
    )
    out(
        type="result",
        subtype="success",
        is_error=False,
        result=f"echo: {word}",
        session_id=session,
        permission_denials=denials,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
