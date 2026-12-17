"""One ``claude --print`` process per turn; the conversation continues with ``--resume``.

The first turn of a new session passes ``--session-id <uuid>`` so the id is known before Claude
answers; once Claude has reported the session (its ``init`` line), later turns resume it. There
is no long-lived process: ``alive`` stays true, and a failing process fails only its turn.

Claude's streaming input stays open until the turn completes so the dashboard can
answer tool permission requests on the same connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.base import AgentSession, RuntimeFailure, SlashCommand
from agent_dashboard.runtime.claude_api.stream import StreamMapper, tool_title

# stream-json lines carry whole tool results; the asyncio default (64 KiB) is too small.
LINE_LIMIT = 32 * 1024 * 1024
CANCEL_GRACE = 5.0


@dataclass
class Launch:
    argv: list[str]
    env: dict[str, str]
    cwd: Path


# (model, session_id, resume) -> how to run claude for one turn.
# (model, session id, resumable, plan mode) -> the process of one turn.
Launcher = Callable[[str | None, str, bool, bool], Launch]


class ClaudeApiSession(AgentSession):
    def __init__(
        self,
        session_id: str,
        *,
        resumable: bool,
        model: str | None,
        launcher: Launcher,
        log_path: Path,
        on_session_id: Callable[[str], None] | None = None,
        plan: bool = False,
    ) -> None:
        super().__init__(session_id)
        self.model = model
        # Turns run in plan mode until the user approves the plan (``ExitPlanMode``): each
        # turn is a new process, so the mode is the session's, not Claude's.
        self.plan = plan
        self._resumable = resumable
        self._launcher = launcher
        self._log_path = log_path
        self._on_session_id = on_session_id
        self._proc: asyncio.subprocess.Process | None = None
        self._cancelled = False
        self._closed = False
        self._permissions: dict[str, tuple[str, dict[str, Any]]] = {}
        # The commands Claude names in the ``init`` line of a turn (names only).
        self._slash: list[SlashCommand] = []

    async def set_model(self, model: str | None, effort: str | None) -> bool:
        # Every turn starts a new process, so a new model applies from the next turn on.
        # Claude Code's --print has no effort setting; ``effort`` is ignored.
        self.model = model
        return True

    async def set_plan(self, on: bool) -> bool:
        self.plan = on  # from the next turn on
        return True

    def slash_commands(self) -> list[SlashCommand]:
        return list(self._slash)

    async def prompt(self, text: str) -> str:
        if self._closed:
            raise RuntimeFailure("session closed")
        self._cancelled = False
        mapper = await self._run(text, emit=True)
        if self._cancelled:
            return "cancelled"
        return mapper.stop_reason

    async def _run(self, text: str, *, emit: bool) -> StreamMapper:
        launch = self._launcher(self.model, self.session_id, self._resumable, self.plan)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        mapper = StreamMapper(self.model)
        stderr = os.open(self._log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            proc = await asyncio.create_subprocess_exec(
                *launch.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                cwd=launch.cwd,
                env=launch.env,
                limit=LINE_LIMIT,
                # Own process group, so cancel stops the tools it started too.
                start_new_session=True,
            )
        except OSError as exc:
            raise RuntimeFailure(f"could not run {launch.argv[0]}: {exc}") from exc
        finally:
            os.close(stderr)  # the child has its own copy
        self._proc = proc
        try:
            assert proc.stdin is not None and proc.stdout is not None
            await self._write(
                {
                    "type": "user",
                    "session_id": self.session_id,
                    "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                    "parent_tool_use_id": None,
                }
            )
            while raw := await proc.stdout.readline():
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(line, dict):
                    continue
                if line.get("type") == "control_request":
                    await self._control_request(line, emit=emit)
                    continue
                if line.get("type") == "control_cancel_request":
                    request_id = line.get("request_id")
                    if (
                        isinstance(request_id, str)
                        and self._permissions.pop(request_id, None) is not None
                    ):
                        self.emit(
                            SessionEvent(
                                kind="permission_response", data={"id": request_id, "choice": None}
                            )
                        )
                    continue
                for event in mapper.feed(line):
                    if emit:
                        self.emit(event)
                if line.get("type") == "system" and line.get("subtype") == "init":
                    self._resumable = True  # Claude has the session now
                    names = line.get("slash_commands")
                    if isinstance(names, list):
                        self._slash = [SlashCommand(name=n) for n in names if isinstance(n, str)]
                if line.get("type") == "result":
                    proc.stdin.close()
            code = await proc.wait()
        finally:
            self._permissions.clear()
            if proc.returncode is None:
                await self._stop(proc)
            self._proc = None
        if mapper.session_id and mapper.session_id != self.session_id:
            self.session_id = mapper.session_id
            if self._on_session_id:
                self._on_session_id(mapper.session_id)
        if mapper.result is None and not self._cancelled:
            raise RuntimeFailure(
                f"claude exited with code {code} before finishing the turn"
                + (f": {tail}" if (tail := self._log_tail()) else "")
                + f" (log: {self._log_path})"
            )
        return mapper

    def _log_tail(self, size: int = 600) -> str:
        try:
            with open(self._log_path, "rb") as handle:
                handle.seek(max(0, handle.seek(0, os.SEEK_END) - size))
                lines = handle.read().decode("utf-8", "replace").strip().splitlines()
        except OSError:
            return ""
        return lines[-1] if lines else ""

    async def _stop(self, proc: asyncio.subprocess.Process) -> None:
        """SIGINT to the process group (Claude saves the session), SIGKILL after a grace."""
        for sig, wait in ((signal.SIGINT, CANCEL_GRACE), (signal.SIGKILL, None)):
            if proc.returncode is not None:
                return
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, sig)
            try:
                await asyncio.wait_for(proc.wait(), wait)
                return
            except TimeoutError:
                continue

    async def cancel(self) -> None:
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        self._cancelled = True
        await self._stop(proc)

    async def _write(self, message: dict[str, Any]) -> None:
        stdin = self._proc.stdin if self._proc else None
        if stdin is None or stdin.is_closing():
            raise RuntimeFailure("Claude's input stream is closed")
        try:
            stdin.write((json.dumps(message) + "\n").encode())
            await stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise RuntimeFailure("Claude's input stream is closed") from exc

    async def _answer(self, request_id: str, response: dict[str, Any]) -> None:
        await self._write(
            {
                "type": "control_response",
                "response": {"subtype": "success", "request_id": request_id, "response": response},
            }
        )

    async def _control_request(self, line: dict[str, Any], *, emit: bool) -> None:
        request_id, request = line.get("request_id"), line.get("request")
        if not isinstance(request_id, str) or not isinstance(request, dict):
            return
        name, tool_input = request.get("tool_name"), request.get("input")
        if (
            request.get("subtype") != "can_use_tool"
            or not isinstance(name, str)
            or not isinstance(tool_input, dict)
        ):
            await self._write(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "error",
                        "request_id": request_id,
                        "error": "Unsupported Claude control request",
                    },
                }
            )
            return
        if not emit or name == "AskUserQuestion":
            await self._answer(
                request_id,
                {
                    "behavior": "deny",
                    "message": "Ask questions in chat."
                    if emit
                    else "No approvals during compaction.",
                },
            )
            return
        self._permissions[request_id] = (name, tool_input)
        self.emit(
            SessionEvent(
                kind="permission_request",
                data={
                    "id": request_id,
                    "title": tool_title(name, tool_input),
                    "input": tool_input,
                    "tool_call": request.get("tool_use_id"),
                    "options": [
                        {"id": "allow", "label": "Allow once", "kind": "allow_once"},
                        {"id": "reject", "label": "Deny", "kind": "reject_once"},
                    ],
                },
            )
        )

    async def respond_permission(self, request_id: str, choice: str) -> None:
        if choice not in {"allow", "reject"}:
            raise RuntimeFailure("Unknown Claude permission choice")
        waiting = self._permissions.pop(request_id, None)
        if waiting is None:
            raise RuntimeFailure("Claude is no longer waiting for this approval")
        name, tool_input = waiting
        if name == "ExitPlanMode" and choice == "allow":
            self.plan = False  # the plan is approved: the next turns may act on it
        response = (
            {"behavior": "allow", "updatedInput": tool_input}
            if choice == "allow"
            else {"behavior": "deny", "message": "The user declined this tool call."}
        )
        await self._answer(request_id, response)

    async def compact(self) -> None:
        if not self._resumable:
            return  # nothing to compact yet
        mapper = await self._run("/compact", emit=False)
        if mapper.stop_reason != "end_turn":
            detail = (mapper.result or {}).get("result") or mapper.stop_reason
            raise RuntimeFailure(f"compaction failed: {str(detail)[:300]}")

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self.cancel()
        self.end_events()
