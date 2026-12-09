"""Stands in for ``claude --print --output-format stream-json``: replays a recorded stream.

``$VENDOR_CLAUDE_STREAM`` names the recording (``fixtures/claude-api-*.jsonl``, written by the
real CLI); its session id is replaced by this run's ``--session-id``/``--resume``. Without it a
turn streams ``echo: <prompt>`` and a successful result. ``$VENDOR_CLAUDE_EXIT`` is the exit
code after the stream. What the process was started with (argv, the key-related environment,
the prompt) is appended to ``$VENDOR_CLAUDE_LOG``.
"""

import json
import os
import sys

argv = sys.argv[1:]


def arg(name):
    return argv[argv.index(name) + 1] if name in argv else None


session = arg("--session-id") or arg("--resume") or "none"
first = sys.stdin.readline()
prompt = json.loads(first)["message"]["content"][0]["text"] if first.strip() else ""
keys = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
)
with open(os.environ["VENDOR_CLAUDE_LOG"], "a") as fh:
    record = {"argv": argv, "env": {k: os.environ.get(k) for k in keys}, "prompt": prompt}
    fh.write(json.dumps(record) + "\n")


def out(line):
    print(json.dumps(line), flush=True)


stream = os.environ.get("VENDOR_CLAUDE_STREAM")
if stream:
    for raw in open(stream):
        line = json.loads(raw)
        if "session_id" in line:
            line["session_id"] = session
        out(line)
else:
    out({"type": "system", "subtype": "init", "session_id": session, "model": "claude-sonnet-5-5"})
    out(
        {
            "type": "assistant",
            "session_id": session,
            "parent_tool_use_id": None,
            "message": {"content": [{"type": "text", "text": f"echo: {prompt}"}]},
        }
    )
    out(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "session_id": session,
            "result": f"echo: {prompt}",
        }
    )
sys.exit(int(os.environ.get("VENDOR_CLAUDE_EXIT", "0")))
