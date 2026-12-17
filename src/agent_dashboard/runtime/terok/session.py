"""An ``AgentSession`` over ACP: one wrapper process per session (PLAN.md 9.3).

The process is any argv speaking ACP on stdio: ``podman exec -i <container> ... terok-claude-acp``
in production, a Python fake agent in tests. The process lives as long as the session; ending
it ends the agent process, so ``close`` only kills the exec, never the container.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import acp
from acp import schema

from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.modelcatalog import thinking
from agent_dashboard.runtime.base import AgentSession, ModelReport, RuntimeFailure, SlashCommand
from agent_dashboard.runtime.terok import model_config
from agent_dashboard.runtime.terok.acp_events import (
    available_commands,
    block_text,
    permission_event,
    pick_option,
)
from agent_dashboard.runtime.terok.subagents import SubagentTracker
from agent_dashboard.store import new_id

log = logging.getLogger(__name__)


class _UnknownNotifications(logging.Filter):
    """Agents send notifications of their own outside ACP (e.g. ``quota/status_update``).

    A notification needs no answer, so one the client does not know is harmless; the acp
    library still logs a traceback for each. This filter turns that into one debug line and
    leaves every other error alone.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        unknown = (
            isinstance(exc, acp.RequestError)
            and exc.code == -32601  # JSON-RPC: method not found
            and record.getMessage().startswith("Unhandled error while handling notification")
        )
        if unknown:
            log.debug("ignoring unknown ACP notification: %s", record.getMessage())
        return not unknown


logging.getLogger("acp.connection").addFilter(_UnknownNotifications())

HANDOVER_PROMPT = (
    "Your context is about to be reset. Write a hand-over summary for your successor: the goal, "
    "what is done, what is in progress, open questions, decisions made, and the files and "
    "commands that matter. Reply with the summary only."
)
SEED_PROMPT = (
    "You continue earlier work whose context was compacted. Hand-over summary from your "
    "previous session:\n\n{summary}\n\nAcknowledge briefly and wait for the next request."
)
STDIO_LIMIT = 16 * 1024 * 1024  # ACP lines carry whole tool outputs
# How long an abandoned turn may take to end after session/cancel before the process is stopped.
CANCEL_GRACE_S = 30.0
STEER_METHOD = "session/steering"  # sent as ``_session/steering`` (an ACP extension method)


class _Client:
    """The ``acp.Client`` side: forwards updates and permission requests to the session."""

    def __init__(self, session: TerokSession) -> None:
        self.session = session

    async def session_update(self, session_id: str, update: Any, **_: Any) -> None:
        self.session._on_update(session_id, update)

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **_: Any
    ) -> schema.RequestPermissionResponse:
        return await self.session._on_permission(tool_call, options, session_id)

    async def auth_status_update(self, **_: Any) -> None:
        """claude-agent-acp reports its login state; nothing to show for it."""

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        log.debug("ignoring ACP extension notification %s", method)


class TerokSession(AgentSession):
    def __init__(
        self,
        argv: Sequence[str],
        cwd: str = "/workspace",
        mcp_servers: list[Any] | None = None,
        native_compact: bool | None = None,
        stderr_log: Path | None = None,
        subagents: bool = True,
        observers: list[Any] | None = None,
        model: str | None = None,
        effort: str | None = None,
        thinking: str | None = None,
        permission_mode: str | None = None,
        plan: bool = False,
        meta: dict[str, Any] | None = None,
    ) -> None:
        super().__init__("")
        # Model and effort to run with (None: the CLI default) and the session's config
        # options as last reported (PLAN.md 11.11, ``model_config``).
        self.model = model
        self.effort = effort
        # The agent's thinking level: at start the stage is chosen from the stages the model
        # reports, also for a model the catalogue does not know yet.
        self.thinking = thinking
        self.permission_mode = permission_mode
        # Every start (new or resumed session) enters the CLI's plan mode (``set_plan``).
        self.plan = plan
        # The value plan mode replaced, set again when plan mode is switched off live.
        self._before_plan: str | None = None
        # Session modes of adapters that report no mode config option: (offered, current).
        self._modes: tuple[list[str], str | None] = ([], None)
        self.config_options: list[Any] = []
        # Ask for ACP subagent mode (PLAN.md 11.4.1); the legacy mapping stays on as fallback.
        self.request_subagents = subagents
        self.observers = observers or []
        self.subagents = SubagentTracker()
        self.can_steer = False
        self.stderr_log = stderr_log
        self._native_compact = native_compact
        self.argv = list(argv)
        self.cwd = cwd
        # ``_meta`` of session/new, resume and load (claude-agent-acp: ``claudeCode.options``).
        self.meta = dict(meta or {})
        self.mcp_servers = mcp_servers or []
        self._stack = contextlib.AsyncExitStack()
        self.conn: acp.client.ClientSideConnection | None = None
        self.process: asyncio.subprocess.Process | None = None
        self.capabilities: schema.AgentCapabilities | None = None
        self.agent_info: Any = None
        # The slash commands the adapter announced (``available_commands_update``) and their names.
        self.announced: list[SlashCommand] = []
        self.commands: list[str] = []
        self.resumed = False
        self._replaying = False
        self._closed = False
        self._permissions: dict[str, tuple[asyncio.Future[str | None], list[Any]]] = {}
        # request id -> the subagent ref it belongs to (absent: the agent's own)
        self._permission_owner: dict[str, str] = {}
        self._capture: list[str] | None = None
        self._turn: asyncio.Task[Any] | None = None

    # ------------------------------------------------------------------ setup

    async def start(self, resume: str | None) -> TerokSession:
        """Spawn the wrapper, initialize, then resume ``resume`` or open a new session."""
        offset = _size(self.stderr_log)
        try:
            # The wrapper's stderr goes to a log file: an unread pipe would stall the agent.
            stderr: Any = subprocess.DEVNULL
            if self.stderr_log is not None:
                self.stderr_log.parent.mkdir(parents=True, exist_ok=True)
                stderr = self._stack.enter_context(self.stderr_log.open("ab"))
            self.conn, self.process = await self._stack.enter_async_context(
                acp.spawn_agent_process(
                    lambda _agent: _Client(self),
                    self.argv[0],
                    *self.argv[1:],
                    env=dict(os.environ),
                    transport_kwargs={"limit": STDIO_LIMIT, "stderr": stderr},
                    use_unstable_protocol=True,  # claude-agent-acp sends auth/status_update
                    observers=self.observers,
                )
            )
            init = await asyncio.wait_for(
                self.conn.initialize(
                    protocol_version=acp.PROTOCOL_VERSION,
                    client_capabilities=schema.ClientCapabilities(
                        fs=schema.FileSystemCapabilities(
                            read_text_file=False, write_text_file=False
                        ),
                        terminal=False,
                        subagents=schema.SubagentCapabilities() if self.request_subagents else None,
                    ),
                    client_info=schema.Implementation(name="agentDashboard", version="0.1"),
                ),
                timeout=120,
            )
            self.capabilities = init.agent_capabilities
            self.agent_info = init.agent_info
            meta = init.field_meta if isinstance(init.field_meta, dict) else {}
            steering = meta.get("steering") if isinstance(meta.get("steering"), dict) else {}
            self.can_steer = steering.get("supported") is True
            if resume and await self._resume(resume):
                self.resumed = True
            else:
                if resume:
                    self.emit(
                        SessionEvent(
                            kind="error",
                            data={"message": f"could not resume session {resume}; started anew"},
                        )
                    )
                await self._new_session()
        except BaseException as exc:
            await self._stack.aclose()
            if isinstance(exc, asyncio.CancelledError):
                raise
            said = _said_since(self.stderr_log, offset)
            raise RuntimeFailure(
                f"ACP session failed to start: {_describe(exc)}"
                + (f". It said: {said}" if said else "")
            ) from exc
        return self

    async def _new_session(self) -> None:
        assert self.conn is not None
        initial = self._initial_config()
        response = await asyncio.wait_for(
            self.conn.new_session(
                cwd=self.cwd, mcp_servers=self.mcp_servers, config_options=initial, **self.meta
            ),
            timeout=300,
        )
        self.session_id = response.session_id
        self.subagents.root = response.session_id
        await self._after_setup(response, initial)

    def _initial_config(self) -> list[Any] | None:
        """Model and effort as ``configOptions`` of the setup request, when the agent takes
        them there (``sessionCapabilities.options``; claude-agent-acp does), model first."""
        caps = self.capabilities.session_capabilities if self.capabilities else None
        if caps is None or getattr(caps, "options", None) is None:
            return None
        entries = [
            schema.InitialSessionConfigOption2(config_id=config_id, value=value)
            for config_id, value in (("model", self.model), ("effort", self.effort))
            if value
        ]
        return entries or None

    async def _after_setup(self, response: Any, initial: list[Any] | None) -> None:
        """Keep the reported config options; set model and effort when the request could not."""
        self.config_options = list(getattr(response, "config_options", None) or [])
        modes = getattr(response, "modes", None)
        if modes is not None:
            offered = [m.id for m in getattr(modes, "available_modes", None) or []]
            self._modes = (offered, getattr(modes, "current_mode_id", None))
        if self.permission_mode:
            mode = model_config.find_option(self.config_options, "mode", ("mode",))
            if mode is not None:
                if mode.current_value != self.permission_mode and not await self._set_option(
                    mode.id, self.permission_mode
                ):
                    raise RuntimeFailure("Claude refused the requested unrestricted mode")
            elif (
                getattr(getattr(response, "modes", None), "current_mode_id", None)
                != self.permission_mode
            ):
                assert self.conn is not None
                await asyncio.wait_for(
                    self.conn.set_session_mode(self.session_id, self.permission_mode), timeout=30
                )
                self._modes = (self._modes[0], self.permission_mode)
        if self.plan and not await self.set_plan(True):
            # Never run an agent meant to plan first without plan mode.
            name = getattr(self.agent_info, "name", None) or "this CLI"
            raise RuntimeFailure(f"{name} offers no plan mode; switch Plan mode off for this agent")
        if self.thinking and await self._fit_thinking(initial):
            return
        if initial is None and (self.model or self.effort):
            await self._apply_choice(self.model, self.effort, live=False)
            return
        effort = model_config.effort_option(self.config_options)
        if self.effort and (effort is None or effort.current_value != self.effort):
            self._note(f"effort {self.effort!r} is not offered for this model; not set")

    async def _fit_thinking(self, initial: list[Any] | None) -> bool:
        """Set the stage of the running model that fits the thinking level; True when done."""
        if initial is None and self.model:
            option = model_config.model_option(self.config_options)
            if option is not None and option.current_value != self.model:
                await self._apply_choice(self.model, None, live=False)
        option = model_config.effort_option(self.config_options)
        if option is None:
            self.effort = None  # this model has no stages: the CLI decides
            return True
        offered = [value for value, _ in model_config.values(option)]
        wanted = thinking.pick(offered, self.thinking) if self.thinking else None
        if wanted is None:
            return False
        self.effort = wanted
        if option.current_value != wanted:
            await self._set_option(option.id, wanted)
        return True

    async def _apply_choice(self, model: str | None, effort: str | None, live: bool) -> bool:
        """Set model, then effort, with ``session/set_config_option``. A None value is left
        alone at start and set to the adapter's ``default`` when live (if it has one). False
        when a value could not be set."""
        ok = True
        choices = ((model, model_config.model_option), (effort, model_config.effort_option))
        for value, find in choices:
            option = find(self.config_options)
            if value is None and not live:
                continue
            if option is None:
                if value is not None:  # e.g. an effort for OpenCode, which has none
                    what = "model" if find is model_config.model_option else "effort"
                    self._note(f"{what} {value!r} is not offered by this agent; not set")
                ok = ok and value is None
                continue
            wanted = value if value is not None else model_config.DEFAULT_VALUE
            if wanted == option.current_value:
                continue
            # A model may be an alias or an unlisted id (the CLI decides); an effort must be
            # one of the stages the current model offers.
            listed = model_config.offers(option, wanted)
            if not listed and (value is None or find is model_config.effort_option):
                if value is not None:
                    self._note(f"effort {value!r} is not offered for this model; not set")
                ok = False
                continue
            ok = await self._set_option(option.id, wanted) and ok
        return ok

    async def _set_option(self, config_id: str, value: str) -> bool:
        assert self.conn is not None
        try:
            response = await asyncio.wait_for(
                self.conn.set_config_option(
                    config_id=config_id, session_id=self.session_id, value=value
                ),
                timeout=60,
            )
        except (acp.RequestError, TimeoutError) as exc:
            self._note(f"could not set {config_id} to {value!r}: {_describe(exc)}")
            return False
        if response.config_options:
            self.config_options = list(response.config_options)
        return True

    def _note(self, message: str) -> None:
        log.warning("%s", message)
        self.emit(SessionEvent(kind="error", data={"message": message}))

    def model_report(self) -> ModelReport | None:
        return model_config.report(self.config_options)

    async def set_plan(self, on: bool) -> bool:
        if self._closed or self.conn is None or not self.session_id:
            return False
        self.plan = on
        option = model_config.plan_option(self.config_options)
        if option is not None:
            current = option.current_value
            if on:
                if current == model_config.PLAN:
                    return True
                self._before_plan = current
                return await self._set_option(option.id, model_config.PLAN)
            if current != model_config.PLAN:
                return True
            back = model_config.leave_plan_value(option, self.permission_mode or self._before_plan)
            return back is not None and await self._set_option(option.id, back)
        offered, current = self._modes
        if model_config.PLAN not in offered:
            return False
        if on:
            if current != model_config.PLAN:
                self._before_plan = current
            target: str | None = model_config.PLAN
        else:
            others = [m for m in offered if m != model_config.PLAN]
            before = self.permission_mode or self._before_plan
            target = before if before in others else (others[0] if others else None)
            if current != model_config.PLAN:
                return True
        if target is None or target == current:
            return target is not None
        try:
            await asyncio.wait_for(self.conn.set_session_mode(self.session_id, target), timeout=30)
        except (acp.RequestError, TimeoutError) as exc:
            self._note(f"could not set mode {target!r}: {_describe(exc)}")
            return False
        self._modes = (offered, target)
        return True

    def slash_commands(self) -> list[SlashCommand]:
        return list(self.announced)

    async def set_model(self, model: str | None, effort: str | None) -> bool:
        if self._closed or self.conn is None or not self.session_id:
            return False
        self.model, self.effort = model, effort
        return await self._apply_choice(model, effort, live=True)

    async def _resume(self, session_id: str) -> bool:
        """``session/resume`` when offered (no replay), else ``session/load`` with replay muted."""
        assert self.conn is not None
        caps = self.capabilities
        session_caps = caps.session_capabilities if caps else None
        self.subagents.root = session_id  # a replay may announce its subagents
        initial = self._initial_config()
        try:
            if session_caps is not None and session_caps.resume is not None:
                response: Any = await asyncio.wait_for(
                    self.conn.resume_session(
                        session_id=session_id,
                        cwd=self.cwd,
                        mcp_servers=self.mcp_servers,
                        config_options=initial,
                        **self.meta,
                    ),
                    timeout=300,
                )
            elif caps is not None and caps.load_session:
                self._replaying = True
                try:
                    response = await asyncio.wait_for(
                        self.conn.load_session(
                            session_id=session_id,
                            cwd=self.cwd,
                            mcp_servers=self.mcp_servers,
                            config_options=initial,
                            **self.meta,
                        ),
                        timeout=300,
                    )
                finally:
                    self._replaying = False
            else:
                return False
        except (acp.RequestError, TimeoutError) as exc:
            log.warning("resuming ACP session %s failed: %s", session_id, _describe(exc))
            return False
        self.session_id = session_id
        self.subagents.root = session_id
        await self._after_setup(response, initial)
        return True

    # ------------------------------------------------------------------ callbacks

    def _on_update(self, session_id: str, update: Any) -> None:
        if self.session_id and not self.subagents.owns_session(session_id):
            return  # neither this session nor a subagent it announced
        if session_id == self.session_id or not self.session_id:
            if getattr(update, "session_update", None) == "config_option_update":
                self.config_options = list(update.config_options or [])
                return
            if getattr(update, "session_update", None) == "current_mode_update":
                self._modes = (self._modes[0], getattr(update, "current_mode_id", None))
            commands = available_commands(update)
            if commands is not None:
                self.announced = commands
                self.commands = [c.name for c in commands]
                return
        events = self.subagents.route(session_id, update)  # learns replayed subagents too
        if self._replaying:
            return  # history of a loaded session is already in the transcript
        for event in events:
            if self._capture is not None and event.kind == "agent_text":
                self._capture.append(event.data["text"])
            self.emit(event)

    async def _on_permission(
        self, tool_call: Any, options: list[Any], session_id: str = ""
    ) -> schema.RequestPermissionResponse:
        request_id = new_id()
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        self._permissions[request_id] = (future, options)
        owner, events = self.subagents.permission_owner(session_id, tool_call)
        for event in events:
            self.emit(event)
        request = permission_event(request_id, tool_call, options)
        if owner is None:
            self.emit(request)
        else:
            self._permission_owner[request_id] = owner
            self.emit(
                SessionEvent(
                    kind="subagent_event",
                    data={"subagent": owner, "event": {"kind": request.kind, "data": request.data}},
                )
            )
        try:
            option_id = await future
        finally:
            self._permissions.pop(request_id, None)
            self._permission_owner.pop(request_id, None)
        if option_id is None:
            return schema.RequestPermissionResponse(
                outcome=schema.DeniedOutcome(outcome="cancelled")
            )
        return schema.RequestPermissionResponse(
            outcome=schema.AllowedOutcome(outcome="selected", option_id=option_id)
        )

    # ------------------------------------------------------------------ AgentSession

    @property
    def alive(self) -> bool:
        return self.process is None or self.process.returncode is None or self._closed

    async def wait_exit(self) -> None:
        if self.process is None:
            await super().wait_exit()
            return
        await self.process.wait()
        if self._closed:  # ended by close(), not by itself
            await super().wait_exit()

    def _require_open(self) -> acp.client.ClientSideConnection:
        if self._closed or self.conn is None:
            raise RuntimeFailure("session closed")
        if self.process is not None and self.process.returncode is not None:
            raise RuntimeFailure(f"agent process exited with code {self.process.returncode}")
        return self.conn

    async def prompt(self, text: str) -> str:
        conn = self._require_open()
        request = conn.prompt(
            session_id=self.session_id, prompt=[schema.TextContentBlock(type="text", text=text)]
        )
        self._turn = asyncio.ensure_future(request)
        exited = asyncio.ensure_future(self.process.wait()) if self.process else None
        try:
            waiters = {self._turn} | ({exited} if exited else set())
            try:
                await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                # The caller gave up on this turn (for example the compaction timeout). The
                # request must end at the agent too, or it keeps running under the next turn.
                await asyncio.shield(self._abandon(self._turn))
                raise
            if not self._turn.done():
                self._turn.cancel()
                code = self.process.returncode if self.process else "?"
                raise RuntimeFailure(f"agent process exited with code {code}")
            if self._turn.cancelled():  # closed during the turn
                return "cancelled"
            try:
                response = self._turn.result()
            except acp.RequestError as exc:
                self._end_legacy("error")
                raise RuntimeFailure(_describe(exc)) from exc
            except (ConnectionError, OSError) as exc:
                code = self.process.returncode if self.process else None
                raise RuntimeFailure(f"agent process exited with code {code}: {exc}") from exc
            self._end_legacy(response.stop_reason)
            return response.stop_reason
        finally:
            if exited and not exited.done():
                exited.cancel()
            self._turn = None

    def _end_legacy(self, stop_reason: str) -> None:
        for event in self.subagents.turn_ended(stop_reason):
            self.emit(event)

    async def _abandon(self, turn: asyncio.Future[Any]) -> None:
        """Cancel ``turn`` at the agent and wait for it to end, at most ``CANCEL_GRACE_S``.

        An agent that does not end the turn in time has its process stopped: the session is
        then dead (``alive`` false) and the agent needs a restart, which is better than a next
        prompt racing a request that still runs.
        """
        if turn.done() or self._closed:
            return
        await self.cancel()
        await asyncio.wait({turn}, timeout=CANCEL_GRACE_S)
        if not turn.done():
            log.warning(
                "agent ignored session/cancel for %ss; stopping its process", CANCEL_GRACE_S
            )
            turn.cancel()
            if self.process is not None and self.process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self.process.kill()

    async def cancel(self) -> None:
        for request_id, (future, _) in list(self._permissions.items()):
            # Requests of subagents in their own sessions are not part of this turn.
            if self.subagents.is_native(self._permission_owner.get(request_id, "")):
                continue
            if not future.done():
                future.set_result(None)
        if self.conn is not None and not self._closed and self.session_id:
            with contextlib.suppress(Exception):
                await self.conn.cancel(session_id=self.session_id)

    def pending_subagent_permissions(self) -> dict[str, str]:
        """Waiting permission requests of subagents: request id -> subagent ref."""
        return dict(self._permission_owner)

    async def cancel_subagent(self, ref: str) -> bool:
        """``session/cancel`` on the child session: only in subagent mode, and only when the
        adapter granted ``cancel`` (claude-agent-acp always does)."""
        if not self.subagents.is_native(ref) or self.conn is None or self._closed:
            return False
        for request_id, owner in list(self._permission_owner.items()):
            entry = self._permissions.get(request_id)
            if owner == ref and entry and not entry[0].done():
                entry[0].set_result(None)
        try:
            await self.conn.cancel(session_id=ref)
        except Exception as exc:  # noqa: BLE001
            log.warning("cancelling subagent %s failed: %s", ref, _describe(exc))
            return False
        return True

    async def steer(self, text: str) -> bool:
        """Inject ``text`` into the running turn with ``_session/steering`` (claude-agent-acp
        advertises it in ``initialize``'s ``_meta.steering``). Without a running turn the
        adapter answers ``promptRequired`` and the host queues a prompt instead."""
        if not self.can_steer or self._turn is None or self.conn is None or self._closed:
            return False
        try:
            result = await asyncio.wait_for(
                self.conn.ext_method(
                    STEER_METHOD,
                    {
                        "sessionId": self.session_id,
                        "prompt": [{"type": "text", "text": text}],
                        "_meta": {"steering": {"idleBehavior": "promptRequired"}},
                    },
                ),
                timeout=30,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("steering failed: %s", _describe(exc))
            return False
        return isinstance(result, dict) and result.get("outcome") == "injected"

    async def respond_permission(self, request_id: str, choice: str) -> None:
        entry = self._permissions.get(request_id)
        if entry is None:
            raise RuntimeFailure(f"no pending permission request {request_id}")
        future, options = entry
        option_id = pick_option(options, choice)
        if option_id is None and choice.lower() not in ("cancel", "cancelled"):
            raise RuntimeFailure(f"unknown choice {choice!r} for permission request {request_id}")
        if not future.done():
            future.set_result(option_id)

    @property
    def native_compact(self) -> bool:
        """Claude's adapter takes ``/compact`` as a prompt; others must advertise it."""
        if self._native_compact is not None:
            return self._native_compact
        return "compact" in self.commands

    async def compact(self) -> None:
        """Native ``/compact`` when the agent offers it, else hand-over summary + new session."""
        if self.native_compact:
            stop = await self.prompt("/compact")
            if stop not in ("end_turn", "cancelled"):
                raise RuntimeFailure(f"/compact ended with {stop}")
            return
        self._capture = []
        try:
            await self.prompt(HANDOVER_PROMPT)
            summary = "".join(self._capture).strip()
        finally:
            self._capture = None
        if not summary:
            raise RuntimeFailure("compaction failed: the agent wrote no hand-over summary")
        await self._new_session()
        await self.prompt(SEED_PROMPT.format(summary=summary))

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for future, _ in list(self._permissions.values()):
            if not future.done():
                future.set_result(None)
        if self._turn is not None:
            self._turn.cancel()
        if self.process is not None and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
        try:
            await asyncio.wait_for(self._stack.aclose(), timeout=10)
        except Exception:  # noqa: BLE001 - closing must not fail
            log.debug("closing ACP session", exc_info=True)
            if self.process is not None and self.process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self.process.kill()
        self.end_events()


def _describe(exc: BaseException) -> str:
    if isinstance(exc, acp.RequestError):
        data = getattr(exc, "data", None)
        return f"{exc}" + (f" ({data})" if data else "")
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


__all__ = ["TerokSession", "block_text"]


def _size(path: Path | None) -> int:
    try:
        return path.stat().st_size if path is not None else 0
    except OSError:
        return 0


def _said_since(path: Path | None, offset: int, lines: int = 3, limit: int = 600) -> str:
    """The last lines the wrapper wrote to stderr during this start (why it stopped)."""
    if path is None:
        return ""
    try:
        with path.open("rb") as f:
            f.seek(offset)
            text = f.read(64 * 1024).decode("utf-8", "replace")
    except OSError:
        return ""
    said = [line.strip() for line in text.splitlines() if line.strip()][-lines:]
    return " / ".join(said)[-limit:]
