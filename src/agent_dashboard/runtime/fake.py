"""In-process runtime with a scripted agent, for tests and development.

The agent echoes each prompt (``echo: <text>``, streamed in chunks). Lines of a prompt that start
with a directive are executed instead of echoed, in order:

=========================  ==================================================================
``send <target> <text>``   write an outbox ``message`` entry (``channel`` = target as given)
``open <node>``            write an outbox ``open`` entry (super mode)
``close <channel>``        write an outbox ``close`` entry
``status <state> [text]``  write an outbox ``status`` entry
``block <text>``           write an outbox ``blocker`` entry
``sleep <seconds>``        wait (cancellable)
``think <text>``           emit ``agent_thought``
``tool <title>``           emit ``tool_call`` then ``tool_update`` (completed)
``permission <title>``     emit ``permission_request`` and wait for ``respond_permission``
``usage <used> [size]``    emit ``usage`` with these numbers (size defaults to 200000)
``error <text>``           emit ``error``; the turn continues
``fail <text>``            raise ``RuntimeFailure``; the turn ends with stop reason ``error``
``die``                    simulate the agent process exiting: the session is dead afterwards
``spawn [bg] <title>[: <role>]``  start a subagent (PLAN.md 11.4) that runs the lines indented
                           below it as its own script (directives work there too, ``spawn``
                           nests; ``fail`` fails the subagent). Without ``bg`` the agent waits
                           for it; with ``bg`` it runs on after the turn, like Claude's
                           background agents in ACP subagent mode
=========================  ==================================================================

Slash commands: the session announces ``FAKE_COMMANDS``; a prompt ``/<one of them> [args]``
answers ``ran /<name> [args]`` instead of an echo, as a CLI that ran it.

Subagents: ``cancel_subagent`` stops one; there is no direct message (``message_subagent`` says
False, as for Claude), so the host relays through the parent: ``steer`` during a turn, or a
prompt starting with the subagent service's relay text, which the fake parent "forwards" by
delivering the message to the named subagent (a finished one answers it and finishes again).

Outbox entries follow PLAN.md 4.1 and land in ``<mailbox>/outbox/``, where WP-C's poller picks
them up exactly as it would for a real agent.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agent_dashboard import safefs
from agent_dashboard.config import Config
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.sessions import SessionEvent
from agent_dashboard.runtime.base import (
    AgentPaths,
    AgentRuntime,
    AgentSession,
    EmbedResult,
    RuntimeFailure,
    RuntimeInfo,
    RuntimeStatus,
    SlashCommand,
)
from agent_dashboard.shared.folder import SharedFolder, SharedFolders, link_slot
from agent_dashboard.store import new_id

DEFAULT_CONTEXT_SIZE = 200_000


def write_json_atomic(directory: Path, payload: dict[str, Any]) -> Path:
    """Write ``<utc timestamp>-<random hex>.json`` via ``*.tmp`` and rename (PLAN.md 4.1)."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    final = directory / f"{stamp}-{secrets.token_hex(4)}.json"
    tmp = final.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload))
    os.replace(tmp, final)
    return final


class _Step:
    """One prompt line; a ``spawn`` line holds the lines indented below it (its script)."""

    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.line = raw.strip()
        self.children: list[_Step] = []

    def script(self) -> str:
        return "\n".join([self.raw, *(child.script() for child in self.children)])


def parse_script(text: str) -> list[_Step]:
    """Lines into steps; lines indented deeper than a ``spawn`` line belong to it."""
    root: list[_Step] = []
    stack: list[tuple[int, list[_Step]]] = [(-1, root)]
    for raw in text.splitlines() or [""]:
        indent = len(raw) - len(raw.lstrip(" "))
        if raw.strip():
            while len(stack) > 1 and indent <= stack[-1][0]:
                stack.pop()
        step = _Step(raw)
        stack[-1][1].append(step)
        if step.line.startswith("spawn "):
            stack.append((indent, step.children))
    return root


RELAY_MARK = "[dashboard] The user sends a message to your subagent"


class _Cancelled(Exception):
    pass


class _SubFailed(Exception):
    pass


class _FakeSub:
    def __init__(self, ref: str, title: str) -> None:
        self.ref = ref
        self.title = title
        self.cancel = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.inbox: list[str] = []
        self.done = False


# What the fake CLI announces as its slash commands.
FAKE_COMMANDS = [
    SlashCommand(name="compact", description="Summarise the conversation to free context"),
    SlashCommand(name="plan", description="Plan before making changes"),
    SlashCommand(name="review", description="Review the current changes", hint="what to review"),
]


class FakeSession(AgentSession):
    def __init__(self, runtime: FakeRuntime, agent: AgentNode, session_id: str) -> None:
        super().__init__(session_id)
        self.runtime = runtime
        self.agent_id = agent.id
        self.mailbox = runtime.mailbox_dir(agent)
        self._cancel = asyncio.Event()
        self._permissions: dict[str, asyncio.Future[str]] = {}
        self._closed = False
        self._exited = asyncio.Event()
        self.context_used = 0
        self.prompts: list[str] = []
        self.steered: list[str] = []
        self.subagents: dict[str, _FakeSub] = {}
        self._turn = False
        # Model and effort the session started with, then each live switch (PLAN.md 11.11).
        self.model = agent.model
        self.effort = agent.effort
        self.model_changes: list[tuple[str | None, str | None]] = []
        # Plan mode it started in, then each live switch.
        self.plan = agent.options.plan_mode
        self.plan_changes: list[bool] = []

    async def set_model(self, model: str | None, effort: str | None) -> bool:
        self.model, self.effort = model, effort
        self.model_changes.append((model, effort))
        return True

    async def set_plan(self, on: bool) -> bool:
        self.plan = on
        self.plan_changes.append(on)
        return True

    def _emit(self, event_kind: str, /, **data: Any) -> None:
        self.emit(SessionEvent(kind=event_kind, data=data))  # type: ignore[arg-type]

    def _emit_as(self, owner: str | None, event_kind: str, /, **data: Any) -> None:
        """Emit for the agent itself (``owner`` None) or as an event of subagent ``owner``."""
        if owner is None:
            self._emit(event_kind, **data)
        else:
            self._emit("subagent_event", subagent=owner, event={"kind": event_kind, "data": data})

    def _outbox(self, kind: str, **fields: Any) -> None:
        entry = {
            "version": 1,
            "id": new_id(),
            "kind": kind,
            "channel": None,
            "to": None,
            "body": "",
            "reply_to": None,
            "args": {},
            "created_at": datetime.now(UTC).isoformat(),
        }
        entry.update(fields)
        write_json_atomic(self.mailbox / "outbox", entry)

    async def _wait(self, awaitable: Any, *cancels: asyncio.Event) -> bool:
        """Await ``awaitable`` unless cancelled first. Returns False when cancelled."""
        cancels = cancels or (self._cancel,)
        task = asyncio.ensure_future(awaitable)
        waiters = [asyncio.ensure_future(c.wait()) for c in cancels]
        done, _ = await asyncio.wait({task, *waiters}, return_when=asyncio.FIRST_COMPLETED)
        for pending in (task, *waiters):
            if pending not in done:
                pending.cancel()
        return task in done and not any(c.is_set() for c in cancels)

    @property
    def alive(self) -> bool:
        return not self._exited.is_set()

    async def wait_exit(self) -> None:
        await self._exited.wait()

    def simulate_exit(self) -> None:
        """The agent process ends by itself (directive ``die``, or tests)."""
        self._exited.set()
        self._cancel.set()
        self._stop_subagents()

    def _stop_subagents(self) -> None:
        for sub in self.subagents.values():
            if sub.task and not sub.task.done():
                sub.task.cancel()

    def slash_commands(self) -> list[SlashCommand]:
        return list(FAKE_COMMANDS)

    async def prompt(self, text: str) -> str:
        if self._closed:
            raise RuntimeFailure("session closed")
        if self._exited.is_set():
            raise RuntimeFailure("agent process exited")
        self._cancel.clear()
        self.prompts.append(text)
        self._turn = True
        try:
            name = text[1:].split(maxsplit=1)[0] if text.startswith("/") and len(text) > 1 else ""
            if name in {c.name for c in FAKE_COMMANDS}:
                self._emit("agent_text", text=f"ran {text.strip()}")
                return "end_turn"
            if text.startswith(RELAY_MARK):
                # Stands in for the parent passing the message on with SendMessage.
                forwarded = self._relay(text)
                self._emit("agent_text", text=f"forwarded to {forwarded or 'nobody'}")
                return "end_turn"
            try:
                echo = await self._run(parse_script(text), None, (self._cancel,))
            except _Cancelled:
                return "cancelled"
        finally:
            self._turn = False
        reply = "echo: " + "\n".join(echo).strip()
        words = reply.split(" ")
        for i in range(0, len(words), 3):
            if self._cancel.is_set():
                return "cancelled"
            chunk = " ".join(words[i : i + 3])
            self._emit("agent_text", text=chunk if i == 0 else " " + chunk)
            await asyncio.sleep(0)
        self.context_used += (len(text) + len(reply)) // 4 + 1
        self._emit("usage", used=self.context_used, size=DEFAULT_CONTEXT_SIZE)
        return "end_turn"

    async def _run(
        self, steps: list[_Step], owner: str | None, cancels: tuple[asyncio.Event, ...]
    ) -> list[str]:
        """Run directive lines for the agent (``owner`` None) or one of its subagents.
        Returns the lines to echo; raises ``_Cancelled``, ``RuntimeFailure`` (the agent) or
        ``_SubFailed`` (a subagent)."""
        echo: list[str] = []
        for step in steps:
            if any(c.is_set() for c in cancels):
                raise _Cancelled
            line = step.line
            word, _, rest = line.strip().partition(" ")
            rest = rest.strip()
            if word == "spawn" and rest:
                echo.append(await self._spawn(rest, step.children, owner, cancels))
            elif word == "send" and rest:
                target, _, body = rest.partition(" ")
                self._outbox("message", channel=target, body=body)
                self._emit_as(
                    owner,
                    "tool_call",
                    id=new_id(),
                    title=f"anet send {target}",
                    kind="other",
                    status="completed",
                    input={"target": target, "body": body},
                )
            elif word == "open" and rest:
                self._outbox("open", to=rest)
            elif word == "close" and rest:
                self._outbox("close", channel=rest)
            elif word == "status" and rest:
                state, _, note = rest.partition(" ")
                self._outbox("status", body=note, args={"status": state})
            elif word == "block" and rest:
                self._outbox("blocker", body=rest)
            elif word == "sleep" and rest:
                if not await self._wait(asyncio.sleep(float(rest)), *cancels):
                    raise _Cancelled
            elif word == "think" and rest:
                self._emit_as(owner, "agent_thought", text=rest)
            elif word == "tool" and rest:
                tool_id = new_id()
                self._emit_as(
                    owner,
                    "tool_call",
                    id=tool_id,
                    title=rest,
                    kind="other",
                    status="pending",
                    input={},
                )
                self._emit_as(owner, "tool_update", id=tool_id, status="completed", output="ok")
            elif word == "permission" and rest:
                request_id = new_id()
                future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
                self._permissions[request_id] = future
                self._emit_as(
                    owner,
                    "permission_request",
                    id=request_id,
                    title=rest,
                    options=[
                        {"id": "allow", "label": "Allow", "kind": "allow_once"},
                        {"id": "reject", "label": "Reject", "kind": "reject_once"},
                    ],
                )
                if not await self._wait(future, *cancels):
                    self._permissions.pop(request_id, None)
                    raise _Cancelled
                echo.append(f"permission {future.result()}")
            elif word == "usage" and rest and owner is None:
                used, _, size = rest.partition(" ")
                self.context_used = int(used)
                self._emit("usage", used=self.context_used, size=int(size or DEFAULT_CONTEXT_SIZE))
            elif word == "error" and rest:
                self._emit_as(owner, "error", message=rest)
            elif word == "fail":
                if owner is not None:
                    raise _SubFailed(rest or "scripted failure")
                raise RuntimeFailure(rest or "scripted failure")
            elif word == "die" and not rest and owner is None:
                self.simulate_exit()
                raise RuntimeFailure("agent process exited (scripted)")
            else:
                echo.append(step.raw)
        return echo

    async def _spawn(
        self,
        spec: str,
        children: list[_Step],
        owner: str | None,
        cancels: tuple[asyncio.Event, ...],
    ) -> str:
        """``spawn [bg] <title>[: <role>]`` with the indented lines as its script."""
        background = spec.startswith("bg ")
        spec = spec[3:].strip() if background else spec
        title, _, role = spec.partition(":")
        title = title.strip() or "Subagent"
        ref = f"sub-{new_id()}"
        sub = _FakeSub(ref, title)
        self.subagents[ref] = sub
        script = textwrap.dedent("\n".join(child.script() for child in children))
        tool_id = new_id()
        self._emit_as(
            owner,
            "tool_call",
            id=tool_id,
            title=f"Agent: {title}",
            kind="think",
            status="in_progress",
            input={"description": title, "prompt": script, "run_in_background": background},
        )
        self._emit(
            "subagent_started",
            subagent=ref,
            parent=owner,
            title=title,
            description=role.strip(),
            prompt=script,
            tool_call=tool_id,
            background=background,
            address=ref,
            can_cancel=True,
        )
        own_cancels = (sub.cancel,) if background else (sub.cancel, *cancels)
        sub.task = asyncio.ensure_future(self._run_sub(sub, script, children, own_cancels))
        if background:
            self._emit_as(owner, "tool_update", id=tool_id, status="completed", output="launched")
            return f"launched {title}"
        await asyncio.wait({sub.task})
        self._emit_as(owner, "tool_update", id=tool_id, status="completed", output=sub.title)
        if any(c.is_set() for c in cancels):
            raise _Cancelled
        return f"{title} done"

    async def _run_sub(
        self, sub: _FakeSub, script: str, steps: list[_Step], cancels: tuple[asyncio.Event, ...]
    ) -> None:
        ref = sub.ref
        self._emit_as(ref, "user_message", text=script, source="parent")
        try:
            echo = await self._run(steps, ref, cancels)
        except _Cancelled:
            sub.done = True
            self._emit(
                "subagent_finished",
                subagent=ref,
                status="failed",
                stop_reason="cancelled",
                result="",
                error="cancelled",
            )
            return
        except _SubFailed as exc:
            sub.done = True
            self._emit_as(ref, "agent_text", text=f"failed: {exc}")
            self._emit(
                "subagent_finished",
                subagent=ref,
                status="failed",
                stop_reason="error",
                result="",
                error=str(exc),
            )
            return
        except asyncio.CancelledError:
            sub.done = True
            raise
        echo += [f"got: {m}" for m in sub.inbox]
        answer = "done: " + "; ".join(e for e in echo if e) if echo else "done"
        sub.done = True
        self._emit_as(ref, "agent_text", text=answer)
        self._emit(
            "subagent_finished",
            subagent=ref,
            status="finished",
            stop_reason="end_turn",
            result=answer,
            error=None,
        )

    def _relay(self, text: str) -> str | None:
        """Deliver a relayed message (``RELAY_TEMPLATE`` of the subagent service) to the
        subagent it names, as the real parent would with SendMessage."""
        match = re.search(r'\(to: "([^"]+)"\)', text)
        _, _, message = text.partition("Message:\n")
        sub = self.subagents.get(match.group(1)) if match else None
        if sub is None or not message:
            return None
        self._emit_as(sub.ref, "user_message", text=message, source="parent")
        if sub.done:  # a finished subagent works again for the message
            self._emit(
                "subagent_started",
                subagent=sub.ref,
                parent=None,
                title=sub.title,
            )
            answer = f"echo: {message}"
            self._emit_as(sub.ref, "agent_text", text=answer)
            self._emit(
                "subagent_finished",
                subagent=sub.ref,
                status="finished",
                stop_reason="end_turn",
                result=answer,
                error=None,
            )
        else:
            sub.inbox.append(message)
        return sub.title

    async def steer(self, text: str) -> bool:
        if not self._turn or self._closed:
            return False
        self.steered.append(text)
        if text.startswith(RELAY_MARK):
            self._relay(text)
        return True

    async def cancel_subagent(self, ref: str) -> bool:
        sub = self.subagents.get(ref)
        if sub is None or sub.done:
            return False
        sub.cancel.set()
        return True

    async def cancel(self) -> None:
        self._cancel.set()

    async def respond_permission(self, request_id: str, choice: str) -> None:
        future = self._permissions.pop(request_id, None)
        if future is None:
            raise RuntimeFailure(f"no pending permission request {request_id}")
        if not future.done():
            future.set_result(choice)

    async def compact(self) -> None:
        self.context_used = max(1, self.context_used // 10)
        self._emit("usage", used=self.context_used, size=DEFAULT_CONTEXT_SIZE)

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._cancel.set()
            self._stop_subagents()
            self.end_events()


class FakeRuntime(AgentRuntime):
    name = "fake"

    def __init__(self, config: Config) -> None:
        self.root = config.runtime_dir("fake")
        self.shared_folders = SharedFolders(config)
        self.running: set[str] = set()
        self.created: set[str] = set()
        self.instructions: dict[str, str] = {}
        # (agent id, target path, command) of every embed run (never executed here).
        self.runs: list[tuple[str, str, str]] = []
        self.sessions: dict[str, FakeSession] = {}

    def describe(self) -> RuntimeInfo:
        return RuntimeInfo(
            name=self.name,
            label="Fake (scripted, for tests)",
            isolated=False,
            options_schema={
                "type": "object",
                "properties": {"note": {"type": "string", "title": "Note"}},
            },
        )

    def _dir(self, agent: AgentNode) -> Path:
        return self.root / agent.id

    async def create(self, agent: AgentNode) -> str:
        # The mailbox layout is the messaging package's job (no-follow helpers).
        for sub in ("mailbox", "workspace"):
            with safefs.dir_fd(self.root, [agent.id, sub], create=True):
                pass
        self.created.add(agent.id)
        return f"fake-{agent.id}"

    async def start(self, agent: AgentNode) -> None:
        if not self._dir(agent).exists():
            raise RuntimeFailure("agent was never created")
        self.running.add(agent.id)

    async def stop(self, agent: AgentNode) -> None:
        self.running.discard(agent.id)
        session = self.sessions.pop(agent.id, None)
        if session:
            await session.close()

    async def delete(self, agent: AgentNode) -> None:
        await self.stop(agent)
        self.created.discard(agent.id)
        shutil.rmtree(self._dir(agent), ignore_errors=True)

    async def status(self, agent: AgentNode) -> RuntimeStatus:
        if agent.id in self.running:
            return RuntimeStatus(state="running")
        if self._dir(agent).exists():
            return RuntimeStatus(state="stopped")
        return RuntimeStatus(state="missing")

    def shared_for(self, agent: AgentNode) -> SharedFolder:
        """The shared folder this agent sees (one per dashboard for now, PLAN.md 7.1)."""
        return self.shared_folders.for_agent(agent)

    def mailbox_dir(self, agent: AgentNode) -> Path:
        return self._dir(agent) / "mailbox"

    def workspace_dir(self, agent: AgentNode) -> Path:
        return self._dir(agent) / "workspace"

    def agent_paths(self, agent: AgentNode) -> AgentPaths:
        return AgentPaths(
            mailbox=str(self.mailbox_dir(agent)),
            workspace=str(self.workspace_dir(agent)),
            shared=str(self.shared_for(agent).root),
        )

    async def install_instructions(self, agent: AgentNode, text: str) -> None:
        # Stands in for a local runtime, where the agent's directory is agent-writable: the
        # write never follows a symlink (PLAN.md 7.1).
        self.instructions[agent.id] = text
        safefs.write_file(self.root, [agent.id, "instructions.md"], text.encode())

    async def embed(
        self,
        agent: AgentNode,
        source: Path,
        mode: Literal["copy", "link"],
        *,
        destination: str | None = None,
        run: str = "",
    ) -> EmbedResult:
        """Copies go into ``workspace/embedded/`` without following anything there; links are
        symlinks in the shared folder's ``links/`` (read-only for an isolated agent; a local
        runtime has no isolation, PLAN.md 7.1). A ``destination`` maps ``~`` to ``home/`` and
        ``/workspace`` to ``workspace/`` of the agent's folder; ``run`` is recorded in
        ``runs``, not executed."""
        if mode == "link":
            slot = link_slot(source)
            path = self.shared_for(agent).make_symlink(slot, source)
            self._link_users(slot, add=agent.id)
            return EmbedResult(target_path=str(path), detail=f"agent sees it at {path}")
        if destination:
            result = await asyncio.to_thread(self._copy_to, agent, source, destination)
        else:
            result = await asyncio.to_thread(self._copy, agent, source)
        if run:
            self.runs.append((agent.id, result.target_path, run))
            result.detail += f"; ran {run!r}"
        return result

    def _copy_to(self, agent: AgentNode, source: Path, destination: str) -> EmbedResult:
        if destination.startswith("~"):
            target = self._dir(agent) / "home" / destination[1:].lstrip("/")
        else:
            target = self.workspace_dir(agent) / destination[len("/workspace") :].lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, symlinks=False, dirs_exist_ok=True)
        else:
            shutil.copyfile(source, target)
        return EmbedResult(target_path=str(target), detail=f"agent sees it at {target}")

    def _copy(self, agent: AgentNode, source: Path) -> EmbedResult:
        with safefs.dir_fd(self.root, [agent.id, "workspace", "embedded"], create=True) as fd:
            name = safefs.unique_name(fd, source.name)
            safefs.copy_tree_into(source, fd, name)
        target = self.workspace_dir(agent) / "embedded" / name
        detail = f"agent sees it at {target}"
        if self._exclude_from_git(agent):
            detail += "; kept out of git via .git/info/exclude"
        return EmbedResult(target_path=str(target), detail=detail)

    def _exclude_from_git(self, agent: AgentNode, line: bytes = b"/embedded/") -> bool:
        """Add ``/embedded/`` to ``.git/info/exclude`` without following anything planted."""
        try:
            with safefs.dir_fd(self.root, [agent.id, "workspace", ".git"]):
                pass
        except (FileNotFoundError, safefs.UnsafePath):
            return False
        parts = [agent.id, "workspace", ".git", "info", "exclude"]
        try:
            old = safefs.read_file(self.root, parts, 1 << 20) or b""
        except safefs.UnsafePath:
            old = b""  # a planted symlink is replaced, never read or written through
        if line not in old.splitlines():
            sep = b"" if not old or old.endswith(b"\n") else b"\n"
            safefs.write_file(self.root, parts, old + sep + line + b"\n")
        return True

    def _link_users(self, slot: str, add: str | None = None, drop: str | None = None) -> set[str]:
        path = self.root / "links.json"
        users: dict[str, list[str]] = json.loads(path.read_text()) if path.exists() else {}
        current = set(users.get(slot, []))
        if add:
            current.add(add)
        if drop:
            current.discard(drop)
        users[slot] = sorted(current)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(users))
        return current

    async def remove_embed(self, agent: AgentNode, target_path: str) -> None:
        target = Path(target_path)
        if target.parent == self.shared_for(agent).links:
            if not self._link_users(target.name, drop=agent.id):
                self.shared_for(agent).remove_link(target.name)
            return
        embedded = self.workspace_dir(agent) / "embedded"
        if target.parent != embedded:
            raise RuntimeFailure(f"{target_path} is not an embed of this agent")
        await asyncio.to_thread(
            safefs.remove, self.root, [agent.id, "workspace", "embedded", target.name]
        )

    async def open_session(self, agent: AgentNode, resume: str | None) -> AgentSession:
        if agent.id not in self.running:
            raise RuntimeFailure("agent is not running")
        session = FakeSession(self, agent, resume or f"fake-session-{new_id()}")
        self.sessions[agent.id] = session
        return session
