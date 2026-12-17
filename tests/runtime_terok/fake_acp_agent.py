"""A scripted ACP agent on stdio, standing in for ``terok-claude-acp`` in tests.

Usage: ``python fake_acp_agent.py <store dir> [--load-only] [--no-resume]``

Sessions persist as JSON in ``<store dir>`` (as Claude keeps them in ``~/.claude``), so a new
process can resume them. Prompt lines are directives:

``think <t>``, ``tool <title>``, ``permission <title>``, ``sleep <s>``, ``plan <entry>``,
``notice-error <t>``, ``/compact``, ``history`` (replies with the earlier prompts of the
session), ``caps`` (replies with the client capabilities it got), ``replay <recording>`` (plays
the agent side of a recorded session, ``runtime/terok/recording.py``: its root session id is
mapped to this session, permission requests are really asked, and what followed the prompt's
response is sent after it); anything else is echoed as ``echo: <line>``. ``session/cancel`` of
any session is logged into ``<store>/cancels.json``.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

import acp
from acp import schema


class FakeAgent:
    def __init__(self, store: Path, load_only: bool, no_resume: bool) -> None:
        self.store = store
        self.load_only = load_only
        self.no_resume = no_resume
        self.conn: Any = None
        self.cancelled: dict[str, asyncio.Event] = {}
        self.client_caps: dict[str, Any] = {}

    def on_connect(self, conn: Any) -> None:
        self.conn = conn

    # -------------------------------------------------------------- storage
    def _path(self, session_id: str) -> Path:
        return self.store / f"{session_id}.json"

    def _history(self, session_id: str) -> list[str]:
        path = self._path(session_id)
        return json.loads(path.read_text()) if path.exists() else []

    def _save(self, session_id: str, history: list[str]) -> None:
        self._path(session_id).write_text(json.dumps(history))

    # -------------------------------------------------------------- protocol
    async def initialize(
        self, protocol_version: int, client_capabilities: Any = None, **_: Any
    ) -> schema.InitializeResponse:
        if client_capabilities is not None:
            self.client_caps = client_capabilities.model_dump(by_alias=True, exclude_none=True)
        session_caps = (
            None
            if self.no_resume
            else schema.SessionCapabilities(resume=schema.SessionResumeCapabilities())
        )
        return schema.InitializeResponse(
            protocol_version=protocol_version,
            agent_capabilities=schema.AgentCapabilities(
                load_session=True, session_capabilities=session_caps
            ),
            agent_info=schema.Implementation(name="fake-acp", version="1"),
            field_meta={"steering": {"supported": True}},
        )

    async def new_session(self, cwd: str, **_: Any) -> schema.NewSessionResponse:
        session_id = str(uuid.uuid4())
        self._save(session_id, [])
        asyncio.get_running_loop().call_later(0.01, self._announce, session_id)
        return schema.NewSessionResponse(session_id=session_id)

    def _announce(self, session_id: str) -> None:
        update = schema.AvailableCommandsUpdate(
            session_update="available_commands_update",
            available_commands=[
                schema.AvailableCommand(name="compact", description="Compact the conversation"),
                schema.AvailableCommand(
                    name="review",
                    description="Review changes",
                    input=schema.AvailableCommandInput(
                        root=schema.UnstructuredCommandInput(hint="branch or commit")
                    ),
                ),
            ],
        )
        asyncio.ensure_future(self.conn.session_update(session_id=session_id, update=update))

    async def resume_session(self, session_id: str, cwd: str, **_: Any) -> Any:
        if not self._path(session_id).exists():
            raise acp.RequestError.invalid_params({"sessionId": "unknown"})
        return schema.ResumeSessionResponse()

    async def load_session(self, session_id: str, cwd: str, **_: Any) -> Any:
        if not self._path(session_id).exists():
            raise acp.RequestError.invalid_params({"sessionId": "unknown"})
        for text in self._history(session_id):  # replay, as session/load does
            await self._text(session_id, f"replayed: {text}")
        return schema.LoadSessionResponse()

    async def cancel(self, session_id: str, **_: Any) -> None:
        self.cancelled.setdefault(session_id, asyncio.Event()).set()
        log = self.store / "cancels.json"
        done = json.loads(log.read_text()) if log.exists() else []
        log.write_text(json.dumps([*done, session_id]))

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method in ("session/steering", "_session/steering"):  # the SDK strips the "_"
            log = self.store / "steered.json"
            done = json.loads(log.read_text()) if log.exists() else []
            log.write_text(json.dumps([*done, params]))
            return {"outcome": "injected"}
        raise acp.RequestError.method_not_found(method)

    async def _replay(self, session_id: str, path: str) -> str:
        """Play the agent side of a recording; returns the recorded stop reason."""
        lines = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
        lines = [x for x in lines if isinstance(x.get("msg"), dict)]
        root = next(
            (
                x["msg"]["params"]["sessionId"]
                for x in lines
                if x["dir"] == "send" and x["msg"].get("method") == "session/prompt"
            ),
            None,
        )
        prompt_id = next(
            (
                x["msg"]["id"]
                for x in lines
                if x["dir"] == "send" and x["msg"].get("method") == "session/prompt"
            ),
            None,
        )

        def mapped(sid: str) -> str:
            return session_id if sid == root else sid

        stop = "end_turn"
        later: list[dict[str, Any]] = []
        target: list[dict[str, Any]] | None = None
        for line in lines:
            msg = line["msg"]
            if line["dir"] != "recv":
                continue
            if msg.get("id") == prompt_id and "result" in msg:
                stop = msg["result"].get("stopReason", "end_turn")
                target = later
                continue
            if target is not None:
                target.append(msg)
            else:
                await self._play(msg, mapped)

        async def rest() -> None:
            await asyncio.sleep(0.05)
            for msg in later:
                await self._play(msg, mapped)

        asyncio.ensure_future(rest())
        return stop

    async def _play(self, msg: dict[str, Any], mapped: Any) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "session/update":
            try:
                note = schema.SessionNotification.model_validate(params)
            except Exception:  # noqa: BLE001 - sent raw, as an adapter would
                await self.conn._conn.send_notification(
                    "session/update", {**params, "sessionId": mapped(params.get("sessionId", ""))}
                )
                return
            await self.conn.session_update(session_id=mapped(note.session_id), update=note.update)
        elif method == "session/request_permission":
            request = schema.RequestPermissionRequest.model_validate(params)
            await self.conn.request_permission(
                session_id=mapped(request.session_id),
                tool_call=request.tool_call,
                options=request.options,
            )

    async def _send(self, session_id: str, update: Any) -> None:
        await self.conn.session_update(session_id=session_id, update=update)

    async def _text(self, session_id: str, text: str) -> None:
        await self._send(
            session_id,
            schema.AgentMessageChunk(
                session_update="agent_message_chunk",
                content=schema.TextContentBlock(type="text", text=text),
            ),
        )

    async def prompt(self, prompt: list[Any], session_id: str, **_: Any) -> schema.PromptResponse:
        cancel = self.cancelled.setdefault(session_id, asyncio.Event())
        cancel.clear()
        text = "".join(getattr(b, "text", "") for b in prompt)
        history = self._history(session_id)
        replies: list[str] = []
        for line in text.splitlines() or [""]:
            word, _, rest = line.strip().partition(" ")
            if word == "think":
                await self._send(
                    session_id,
                    schema.AgentThoughtChunk(
                        session_update="agent_thought_chunk",
                        content=schema.TextContentBlock(type="text", text=rest),
                    ),
                )
            elif word == "tool":
                await self._send(
                    session_id,
                    schema.ToolCallStart(
                        session_update="tool_call",
                        tool_call_id="t1",
                        title=rest,
                        kind="execute",
                        status="pending",
                        raw_input={"command": rest},
                    ),
                )
                await self._send(
                    session_id,
                    schema.ToolCallProgress(
                        session_update="tool_call_update",
                        tool_call_id="t1",
                        status="completed",
                        content=[
                            schema.ContentToolCallContent(
                                type="content",
                                content=schema.TextContentBlock(type="text", text="done"),
                            )
                        ],
                    ),
                )
            elif word == "permission":
                response = await self.conn.request_permission(
                    session_id=session_id,
                    tool_call=schema.ToolCallUpdate(tool_call_id="p1", title=rest),
                    options=[
                        schema.PermissionOption(option_id="yes", name="Allow", kind="allow_once"),
                        schema.PermissionOption(option_id="no", name="Reject", kind="reject_once"),
                    ],
                )
                outcome = response.outcome
                replies.append(f"permission {getattr(outcome, 'option_id', outcome.outcome)}")
            elif word == "sleep":
                try:
                    await asyncio.wait_for(cancel.wait(), float(rest))
                    return schema.PromptResponse(stop_reason="cancelled")
                except TimeoutError:
                    pass
            elif word == "plan":
                await self._send(
                    session_id,
                    schema.AgentPlanUpdate(
                        session_update="plan",
                        entries=[schema.PlanEntry(content=rest, priority="high", status="pending")],
                    ),
                )
            elif word == "notice-error":
                await self._send(
                    session_id,
                    schema.SessionUpdateNotice(
                        session_update="notice", severity="error", title=rest
                    ),
                )
            elif word == "/compact":
                await self._send(
                    session_id,
                    schema.SessionUpdateCompactionUpdate(
                        session_update="compaction_update", compaction_id="c1", status="in_progress"
                    ),
                )
                await self._send(
                    session_id,
                    schema.SessionUpdateCompactionUpdate(
                        session_update="compaction_update",
                        compaction_id="c1",
                        status="completed",
                        summary=[schema.TextContentBlock(type="text", text="short summary")],
                    ),
                )
                history = ["(compacted)"]
                self._save(session_id, history)
                await self._send(
                    session_id,
                    schema.UsageUpdate(session_update="usage_update", used=10, size=1000),
                )
                return schema.PromptResponse(stop_reason="end_turn")
            elif word == "caps":
                replies.append("caps: " + json.dumps(self.client_caps, sort_keys=True))
            elif word == "replay":
                return schema.PromptResponse(stop_reason=await self._replay(session_id, rest))
            elif word == "history":
                replies.append("history: " + " | ".join(history))
            else:
                replies.append(f"echo: {line}")
        history.append(text)
        self._save(session_id, history)
        if replies:
            await self._text(session_id, "\n".join(replies))
        used = sum(len(h) for h in history)
        await self._send(
            session_id, schema.UsageUpdate(session_update="usage_update", used=used, size=1000)
        )
        return schema.PromptResponse(stop_reason="end_turn")


async def main() -> None:
    store = Path(sys.argv[1])
    store.mkdir(parents=True, exist_ok=True)
    agent = FakeAgent(store, "--load-only" in sys.argv, "--no-resume" in sys.argv)
    await acp.run_agent(agent)


if __name__ == "__main__":
    asyncio.run(main())
