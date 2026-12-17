"""An ACP agent on stdio that answers with a vendor adapter's recorded messages.

Usage: ``python replay_agent.py <recording> <log> [--silent-exit] [--codex-authed]``

The setup answers (``initialize``, ``session/new`` and the notifications sent before them) are
the recorded raw JSON-RPC of the real adapter (``tools/probe_vendors.py``), sent unchanged
except for the request id, so the dashboard's ACP client parses exactly what the vendor sends.
Everything after setup is played the way the adapters behave:

* ``session/new`` applies the ``configOptions`` it was given that the option offers (entries
  it does not offer are skipped, as claude-agent-acp does);
* ``session/set_config_option`` changes an offered value and answers the options, else
  answers an error; ``session/set_mode`` changes the mode;
* ``session/resume`` and ``session/load`` answer the recorded setup state;
* ``session/prompt``: ``auth-error`` answers the adapter's "Authentication required" error,
  anything else streams ``echo: <text>`` and ends the turn.

Every message received is appended to ``<log>`` as one JSON line. ``--silent-exit`` exits at
once without a byte, like ``npx @zed-industries/codex-acp`` without a network.
``--codex-authed`` answers ``session/new`` as codex-acp 0.16 does once logged in (written from
its source, as ``runtime/terok/model_config.py`` describes it; a live capture needs a login).
``--codex-plan`` adds the options of codex-acp 2.13 (source read): its approval ``mode`` and
``collaboration_mode`` (``default`` or ``plan``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

CODEX_AUTHED = {
    "sessionId": "019a-codex-session",
    "configOptions": [
        {
            "id": "model",
            "name": "Model",
            "category": "model",
            "type": "select",
            "currentValue": "gpt-5-codex",
            "options": [
                {"value": "gpt-5-codex", "name": "gpt-5-codex"},
                {"value": "gpt-5", "name": "gpt-5"},
            ],
        },
        {
            "id": "reasoning_effort",
            "name": "Reasoning effort",
            "category": "thought_level",
            "type": "select",
            "currentValue": "medium",
            "options": [
                {"value": "low", "name": "Low"},
                {"value": "medium", "name": "Medium"},
                {"value": "high", "name": "High"},
            ],
        },
    ],
}


CODEX_PLAN_OPTIONS = [
    {
        "id": "mode",
        "name": "Mode",
        "category": "mode",
        "type": "select",
        "currentValue": "auto",
        "options": [
            {"value": "read-only", "name": "Read Only"},
            {"value": "auto", "name": "Default"},
            {"value": "full-access", "name": "Full Access"},
        ],
    },
    {
        "id": "collaboration_mode",
        "name": "Collaboration mode",
        "category": "collaboration_mode",
        "type": "select",
        "currentValue": "default",
        "options": [
            {"value": "default", "name": "Default"},
            {"value": "plan", "name": "Plan", "description": "Plan before making changes"},
        ],
    },
]


def setup_answers(recording: Path) -> dict[str, list[dict[str, Any]]]:
    """Per request method: the recorded messages the adapter sent up to its answer."""
    answers: dict[str, list[dict[str, Any]]] = {}
    pending: tuple[str, Any] | None = None
    for raw in recording.read_text().splitlines():
        line = json.loads(raw)
        msg = line.get("msg")
        if not isinstance(msg, dict):
            continue
        if line["dir"] == "send" and "method" in msg and "id" in msg:
            pending = (msg["method"], msg["id"])
            answers[pending[0]] = []
        elif line["dir"] == "recv" and pending is not None:
            answers[pending[0]].append(msg)
    return answers


class Replay:
    def __init__(
        self, recording: Path, log: Path, codex_authed: bool, codex_plan: bool = False
    ) -> None:
        self.answers = setup_answers(recording)
        if codex_authed:
            result = json.loads(json.dumps(CODEX_AUTHED))
            if codex_plan:
                result["configOptions"] += CODEX_PLAN_OPTIONS
            self.answers["session/new"] = [{"jsonrpc": "2.0", "id": 0, "result": result}]
        self.log = log
        self.state: dict[str, Any] = {}

    def send(self, msg: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()

    def reply(self, msg_id: Any, result: Any = None, error: dict | None = None) -> None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id}
        if error is not None:
            body["error"] = error
        else:
            body["result"] = result if result is not None else {}
        self.send(body)

    def replay(self, method: str, msg_id: Any) -> dict[str, Any] | None:
        """Send the recorded answer of ``method`` (notifications first); returns its result."""
        recorded = self.answers.get(method)
        if not recorded:
            return None
        *notes, answer = recorded
        for note in notes:
            self.send(note)
        answer = json.loads(json.dumps(answer))
        answer["id"] = msg_id
        if "result" in answer and method == "session/new":
            self.state = answer["result"]
            self._apply_initial(self._params.get("configOptions") or [])
        self.send(answer)
        return answer.get("result")

    def _apply_initial(self, entries: list[dict[str, Any]]) -> None:
        for entry in entries:
            option = self._option(entry.get("configId"))
            if option is not None and entry.get("value") in self._values(option):
                option["currentValue"] = entry["value"]

    def _option(self, config_id: Any) -> dict[str, Any] | None:
        for option in self.state.get("configOptions") or []:
            if option.get("id") == config_id:
                return option
        return None

    @staticmethod
    def _values(option: dict[str, Any]) -> list[str]:
        found = []
        for entry in option.get("options") or []:
            for item in entry.get("options") or [entry]:
                found.append(item["value"])
        return found

    def handle(self, msg: dict[str, Any]) -> None:
        method, msg_id = msg.get("method"), msg.get("id")
        self._params = msg.get("params") or {}
        if method is None or msg_id is None:
            return  # a notification (session/cancel) or an answer: logged only
        if method in ("initialize", "session/new"):
            if self.replay(method, msg_id) is None:
                self.reply(msg_id, error={"code": -32601, "message": f"{method} not recorded"})
            return
        if method in ("session/resume", "session/load"):
            result = {k: v for k, v in self.state.items() if k != "sessionId"}
            self.reply(msg_id, result)
            return
        if method == "session/set_config_option":
            option = self._option(self._params.get("configId"))
            value = self._params.get("value")
            if option is None or value not in self._values(option):
                self.reply(msg_id, error={"code": -32602, "message": f"invalid value {value!r}"})
                return
            option["currentValue"] = value
            if option.get("category") == "mode" and isinstance(self.state.get("modes"), dict):
                self.state["modes"]["currentModeId"] = value
            self.reply(msg_id, {"configOptions": self.state.get("configOptions") or []})
            return
        if method == "session/set_mode":
            if isinstance(self.state.get("modes"), dict):
                self.state["modes"]["currentModeId"] = self._params.get("modeId")
            self.reply(msg_id, {})
            return
        if method == "session/prompt":
            text = "".join(
                block.get("text", "")
                for block in self._params.get("prompt") or []
                if block.get("type") == "text"
            )
            if text.strip() == "auth-error":
                self.reply(msg_id, error={"code": -32000, "message": "Authentication required"})
                return
            self.send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": self._params.get("sessionId"),
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": f"echo: {text}"},
                        },
                    },
                }
            )
            self.reply(msg_id, {"stopReason": "end_turn"})
            return
        self.reply(msg_id, error={"code": -32601, "message": f"{method} not supported"})


def main() -> int:
    recording, log = Path(sys.argv[1]), Path(sys.argv[2])
    if "--silent-exit" in sys.argv:
        return 0
    replay = Replay(recording, log, "--codex-authed" in sys.argv, "--codex-plan" in sys.argv)
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        with log.open("a") as fh:
            fh.write(json.dumps(msg) + "\n")
        replay.handle(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
