"""Translate ACP ``session/update`` payloads into the app's normalized ``SessionEvent``s.

Pure functions over ``acp.schema`` models, so they are tested against hand-built messages.
Kinds and data shapes follow ``domain/sessions.py``.
"""

from __future__ import annotations

import json
from typing import Any

from acp import schema

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.base import SlashCommand


def _event(event_kind: str, /, **data: Any) -> SessionEvent:
    return SessionEvent(kind=event_kind, data=data)  # type: ignore[arg-type]


def block_text(block: Any) -> str:
    """Text of one ACP content block (text, resource link, embedded text resource)."""
    if block is None:
        return ""
    if isinstance(block, schema.TextContentBlock):
        return block.text
    text = getattr(block, "text", None)
    if isinstance(text, str):
        return text
    resource = getattr(block, "resource", None)
    if resource is not None and isinstance(getattr(resource, "text", None), str):
        return resource.text
    uri = getattr(block, "uri", None)
    if isinstance(uri, str):
        return uri
    kind = getattr(block, "type", "content")
    return f"[{kind}]"


def tool_content_text(content: list[Any] | None) -> str:
    """Flatten tool call content (content blocks, diffs, terminals) to display text."""
    parts: list[str] = []
    for item in content or []:
        if isinstance(item, schema.ContentToolCallContent):
            parts.append(block_text(item.content))
        elif getattr(item, "type", None) == "diff":
            parts.append(f"edit {getattr(item, 'path', '')}")
        elif getattr(item, "type", None) == "session":
            continue  # a link to a subagent's session (subagents.py), not output
        elif getattr(item, "type", None) == "terminal":
            parts.append(f"[terminal {getattr(item, 'terminal_id', '')}]")
        else:
            parts.append(block_text(item))
    return "\n".join(p for p in parts if p)


def _raw(value: Any) -> Any:
    """Raw tool input/output as JSON-able data."""
    if value is None:
        return None
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def translate_update(update: Any) -> list[SessionEvent]:
    """Normalized events for one ACP session update (empty for updates the app ignores)."""
    if isinstance(update, schema.AgentMessageChunk):
        text = block_text(update.content)
        return [_event("agent_text", text=text)] if text else []
    if isinstance(update, schema.AgentThoughtChunk):
        text = block_text(update.content)
        return [_event("agent_thought", text=text)] if text else []
    if isinstance(update, schema.ToolCallStart):
        events = [
            _event(
                "tool_call",
                id=update.tool_call_id,
                title=update.title,
                kind=update.kind or "other",
                status=update.status or "pending",
                input=_raw(update.raw_input) or {},
            )
        ]
        output = tool_content_text(update.content)
        if output or update.raw_output is not None:
            events.append(
                _event(
                    "tool_update",
                    id=update.tool_call_id,
                    status=update.status or "pending",
                    output=output or _raw(update.raw_output),
                )
            )
        return events
    if isinstance(update, schema.ToolCallProgress):
        data: dict[str, Any] = {
            "id": update.tool_call_id,
            "status": update.status,
            "output": tool_content_text(update.content) or _raw(update.raw_output),
        }
        if update.title:
            data["title"] = update.title
        if update.raw_input is not None:
            data["input"] = _raw(update.raw_input)
        return [_event("tool_update", **data)]
    if isinstance(update, schema.UsageUpdate):
        return [_event("usage", used=update.used, size=update.size)]
    if isinstance(update, schema.AgentPlanUpdate):
        lines = [f"- [{e.status}] {e.content}" for e in update.entries]
        return [_event("agent_thought", text="Plan:\n" + "\n".join(lines))] if lines else []
    if isinstance(update, schema.SessionUpdateCompactionUpdate):
        status = update.status if isinstance(update.status, str) else "in_progress"
        events = []
        if status == "in_progress":
            events.append(
                _event(
                    "tool_call",
                    id=update.compaction_id,
                    title="Compacting context",
                    kind="other",
                    status="in_progress",
                    input={},
                )
            )
        else:
            summary = "\n".join(block_text(b) for b in update.summary or [])
            events.append(
                _event(
                    "tool_update",
                    id=update.compaction_id,
                    status="failed" if update.error else "completed",
                    output=update.error or summary,
                )
            )
        return events
    if isinstance(update, schema.SessionUpdateNotice):
        if update.severity == "error":
            message = update.title + (f": {update.description}" if update.description else "")
            return [_event("error", message=message)]
        return []
    return []


def available_commands(update: Any) -> list[SlashCommand] | None:
    """The commands of an ``available_commands_update``, else None."""
    if not isinstance(update, schema.AvailableCommandsUpdate):
        return None
    found = []
    for command in update.available_commands:
        given = getattr(command.input, "root", command.input)
        hint = getattr(given, "hint", None) or None
        found.append(SlashCommand(name=command.name, description=command.description, hint=hint))
    return found


def permission_event(request_id: str, tool_call: Any, options: list[Any]) -> SessionEvent:
    title = getattr(tool_call, "title", None) or "Permission requested"
    data: dict[str, Any] = {
        "id": request_id,
        "title": title,
        "options": [{"id": o.option_id, "label": o.name, "kind": o.kind} for o in options],
    }
    raw = getattr(tool_call, "raw_input", None)
    if raw is not None:
        data["input"] = _raw(raw)
    tool_id = getattr(tool_call, "tool_call_id", None)
    if tool_id:
        data["tool_call"] = tool_id
    return _event("permission_request", **data)


def pick_option(options: list[Any], choice: str) -> str | None:
    """Resolve a user choice to an ACP option id.

    ``choice`` is an option id, an option kind (``allow_once``...), or a generic ``allow`` /
    ``reject`` (``deny``, ``cancel`` are aliases of reject), which picks the first option of
    the matching family.
    """
    ids = [o.option_id for o in options]
    if choice in ids:
        return choice
    for option in options:
        if option.kind == choice:
            return option.option_id
    family = {"allow": "allow", "yes": "allow", "reject": "reject", "deny": "reject"}.get(
        choice.lower()
    )
    if family:
        for prefix in ("_once", "_always"):
            for option in options:
                if option.kind == family + prefix:
                    return option.option_id
    return None
