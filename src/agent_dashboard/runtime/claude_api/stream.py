"""Map ``claude --print --output-format stream-json --verbose`` lines to ``SessionEvent``s.

One JSON object per line:

* ``{"type": "system", "subtype": "init", "session_id", "model", ...}``
* ``{"type": "system", "subtype": "api_retry", "attempt", "max_retries", "retry_delay_ms",
  "error_status"}`` while the API cannot be reached
* ``{"type": "assistant", "message": {"content": [text | thinking | tool_use], "usage"},
  "parent_tool_use_id"}``
* ``{"type": "user", "message": {"content": [tool_result, ...]}, "parent_tool_use_id"}``
* ``{"type": "result", "subtype": "success" | "error_...", "is_error", "result",
  "session_id", "permission_denials", "api_error_status", "api_error_type"}``; an API error
  (a bad key: 401) comes as ``subtype: success`` with ``is_error: true``

Messages with a ``parent_tool_use_id`` come from a subagent (the ``Task``/``Agent`` tool call
with that id): they become ``subagent_event``s, and the subagent starts with that tool call and
finishes with its result (PLAN.md 11.4).
"""

from __future__ import annotations

from typing import Any

from agent_dashboard.domain.sessions import SessionEvent

DEFAULT_CONTEXT_SIZE = 200_000
LONG_CONTEXT_SIZE = 1_000_000
MAX_OUTPUT = 20_000
SUBAGENT_TOOLS = {"Task", "Agent"}
TOOL_KINDS = {
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "edit",
    "NotebookEdit": "edit",
    "Grep": "search",
    "Glob": "search",
    "LS": "search",
    "Bash": "execute",
    "BashOutput": "execute",
    "WebFetch": "fetch",
    "WebSearch": "fetch",
    "Task": "think",
    "Agent": "think",
}
# The input field that best says what a tool call does, for its title.
TITLE_FIELDS = ("command", "file_path", "notebook_path", "pattern", "url", "query", "description")


def context_size(model: str | None) -> int:
    return LONG_CONTEXT_SIZE if model and "[1m]" in model else DEFAULT_CONTEXT_SIZE


def tool_title(name: str, tool_input: dict[str, Any]) -> str:
    for field in TITLE_FIELDS:
        value = tool_input.get(field)
        if isinstance(value, str) and value.strip():
            detail = " ".join(value.split())
            if len(detail) > 120:
                detail = detail[:119] + "…"
            return f"{name}: {detail}"
    return name


def result_text(content: Any) -> str:
    """Text of a ``tool_result`` content (a string or a list of blocks), shortened."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(
            str(block.get("text", "")) if isinstance(block, dict) else str(block)
            for block in content
            if not isinstance(block, dict) or block.get("type") == "text"
        )
    else:
        text = "" if content is None else str(content)
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n[... output shortened]"


def _event(owner: str | None, event_kind: str, /, **data: Any) -> SessionEvent:
    """An event of the agent itself (``owner`` None) or of subagent ``owner``."""
    if owner is None:
        return SessionEvent(kind=event_kind, data=data)  # type: ignore[arg-type]
    return SessionEvent(
        kind="subagent_event",
        data={"subagent": owner, "event": {"kind": event_kind, "data": data}},
    )


class StreamMapper:
    """Feeds on the parsed lines of one ``claude --print`` run."""

    def __init__(self, model: str | None = None) -> None:
        self.session_id: str | None = None
        self.model = model
        self.result: dict[str, Any] | None = None
        self._subagents: set[str] = set()

    @property
    def stop_reason(self) -> str:
        if self.result is None:
            return "error"
        subtype = self.result.get("subtype")
        if subtype == "success" and not self.result.get("is_error"):
            return "end_turn"
        if subtype == "error_max_turns":
            return "max_turns"
        return "error"

    def feed(self, line: dict[str, Any]) -> list[SessionEvent]:
        kind = line.get("type")
        if isinstance(line.get("session_id"), str):
            self.session_id = line["session_id"]
        if kind == "system":
            if line.get("subtype") == "init" and isinstance(line.get("model"), str):
                self.model = self.model or line["model"]
            if line.get("subtype") == "api_retry":
                return self._api_retry(line)
            return []
        owner = line.get("parent_tool_use_id") or None
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        if kind == "assistant":
            return self._assistant(owner, message)
        if kind == "user":
            return self._user(owner, message)
        if kind == "result":
            return self._result(line)
        return []

    @staticmethod
    def _api_retry(line: dict[str, Any]) -> list[SessionEvent]:
        """The CLI retries an API request it could not make (no network, DNS, 5xx) up to
        ``max_retries`` times with growing delays and says nothing else meanwhile: without
        these notices an unreachable API looks like a stuck turn for minutes. Shown at the
        first retry, every third and the last."""
        attempt, most = line.get("attempt"), line.get("max_retries")
        if not isinstance(attempt, int) or not isinstance(most, int):
            return []
        if attempt != 1 and attempt % 3 and attempt != most:
            return []
        status = line.get("error_status")
        cause = (
            f"the API answered {status}"
            if status
            else "no answer from the API server (network, DNS or firewall)"
        )
        delay = line.get("retry_delay_ms")
        wait = f" in {delay / 1000:.0f} s" if isinstance(delay, int | float) else ""
        return [
            _event(
                None,
                "error",
                message=f"Claude API not reachable: {cause}; retry {attempt} of {most}{wait}",
            )
        ]

    def _assistant(self, owner: str | None, message: dict[str, Any]) -> list[SessionEvent]:
        events: list[SessionEvent] = []
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block_type == "text" and block.get("text"):
                events.append(_event(owner, "agent_text", text=block["text"]))
            elif block_type == "thinking" and block.get("thinking"):
                events.append(_event(owner, "agent_thought", text=block["thinking"]))
            elif block_type == "tool_use":
                events.extend(self._tool_use(owner, block))
        usage = message.get("usage")
        if owner is None and isinstance(usage, dict):
            used = sum(
                int(usage.get(key) or 0)
                for key in (
                    "input_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                    "output_tokens",
                )
            )
            if used:
                events.append(_event(None, "usage", used=used, size=context_size(self.model)))
        return events

    def _tool_use(self, owner: str | None, block: dict[str, Any]) -> list[SessionEvent]:
        tool_id = str(block.get("id") or "")
        name = str(block.get("name") or "tool")
        tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
        events = [
            _event(
                owner,
                "tool_call",
                id=tool_id,
                title=tool_title(name, tool_input),
                kind=TOOL_KINDS.get(name, "other"),
                status="in_progress",
                input=tool_input,
            )
        ]
        if name in SUBAGENT_TOOLS and tool_id:
            self._subagents.add(tool_id)
            events.append(
                SessionEvent(
                    kind="subagent_started",
                    data={
                        "subagent": tool_id,
                        "parent": owner,
                        "title": str(tool_input.get("description") or "Subagent"),
                        "description": str(tool_input.get("subagent_type") or ""),
                        "prompt": str(tool_input.get("prompt") or ""),
                        "tool_call": tool_id,
                        "background": bool(tool_input.get("run_in_background")),
                        "address": None,
                        "can_cancel": False,
                    },
                )
            )
        return events

    def _user(self, owner: str | None, message: dict[str, Any]) -> list[SessionEvent]:
        content = message.get("content")
        if not isinstance(content, list):
            return []
        events: list[SessionEvent] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_id = str(block.get("tool_use_id") or "")
            failed = bool(block.get("is_error"))
            output = result_text(block.get("content"))
            events.append(
                _event(
                    owner,
                    "tool_update",
                    id=tool_id,
                    status="failed" if failed else "completed",
                    output=output,
                )
            )
            if tool_id in self._subagents:
                self._subagents.discard(tool_id)
                events.append(
                    SessionEvent(
                        kind="subagent_finished",
                        data={
                            "subagent": tool_id,
                            "status": "failed" if failed else "finished",
                            "stop_reason": "error" if failed else "end_turn",
                            "result": "" if failed else output,
                            "error": output if failed else None,
                        },
                    )
                )
        return events

    def _result(self, line: dict[str, Any]) -> list[SessionEvent]:
        self.result = line
        events: list[SessionEvent] = []
        if line.get("is_error") or line.get("subtype") != "success":
            detail = line.get("result") or line.get("subtype") or "unknown error"
            events.append(_event(None, "error", message=f"Claude: {detail}"))
        denied = sorted(
            {
                str(item.get("tool_name"))
                for item in line.get("permission_denials") or []
                if isinstance(item, dict) and item.get("tool_name")
            }
        )
        if denied:
            events.append(
                _event(
                    None,
                    "error",
                    message="Claude denied permission for: " + ", ".join(denied) + ".",
                )
            )
        # Subagents whose result never came (the turn ended or failed first).
        for ref in sorted(self._subagents):
            events.append(
                SessionEvent(
                    kind="subagent_finished",
                    data={
                        "subagent": ref,
                        "status": "failed",
                        "stop_reason": "cancelled",
                        "result": "",
                        "error": "the turn ended before the subagent finished",
                    },
                )
            )
        self._subagents.clear()
        return events
