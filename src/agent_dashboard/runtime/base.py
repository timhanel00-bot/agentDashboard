"""The runtime seam (PLAN.md section 5). Nothing outside ``runtime/<name>/`` knows a backend."""

from __future__ import annotations

import abc
import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.sessions import SessionEvent


class RuntimeFailure(Exception):
    """Raised by runtimes for expected failures; the API maps it to HTTP 409."""


class RuntimeInfo(DomainModel):
    name: str
    label: str
    isolated: bool
    # JSON schema of ``AgentNode.runtime_options`` for the create dialog.
    options_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    available: bool = True
    detail: str = ""
    # Set by the registry: true for the runtime the create dialog preselects.
    default: bool = False


class RuntimeStatus(DomainModel):
    state: Literal["running", "stopped", "starting", "missing", "error", "unknown"]
    detail: str = ""


class AgentPaths(DomainModel):
    """Paths as the agent itself sees them (inside its container, for example)."""

    mailbox: str
    workspace: str
    # The host-owned shared folder (skills, bin/anet, links), read-only for the agent.
    shared: str


class EmbedResult(DomainModel):
    target_path: str
    detail: str = ""


class SetupStep(DomainModel):
    """A change outside the agent that the user must confirm before the agent can start
    (for terok: adding the shared folder mount to a project's ``run.podman_args``)."""

    id: str
    text: str
    # Projects the dashboard did not create need a second, explicit confirmation.
    second_confirmation: str | None = None


class SetupRequired(RuntimeFailure):
    """Raised by ``start`` when ``pending_setup`` is not empty; carries the steps."""

    def __init__(self, steps: list[SetupStep]) -> None:
        super().__init__("needs your confirmation first: " + " ".join(step.text for step in steps))
        self.steps = steps


def missing_options(info: RuntimeInfo, options: dict[str, Any]) -> list[tuple[str, str]]:
    """``(key, title)`` of options the runtime's schema requires that have no value and no
    schema default (for terok: the project)."""
    schema = info.options_schema or {}
    properties = schema.get("properties") or {}
    missing = []
    for key in schema.get("required") or []:
        prop = properties.get(key) or {}
        if options.get(key) in (None, "") and prop.get("default") in (None, ""):
            missing.append((key, str(prop.get("title") or key)))
    return missing


class ModelOption(DomainModel):
    id: str
    label: str


class ModelReport(DomainModel):
    """What a live session says about models (PLAN.md 11.11): the models its CLI offers and
    the effort stages of the model it runs now."""

    models: list[ModelOption] = Field(default_factory=list)
    current_model: str | None = None
    efforts: list[ModelOption] = Field(default_factory=list)
    current_effort: str | None = None


class SlashCommand(DomainModel):
    """A command the agent's CLI takes as a prompt that starts with ``/<name>`` (ACP
    ``available_commands_update``); the user's chat passes it through unchanged."""

    name: str
    description: str = ""
    # What to type after the name, when it takes an argument.
    hint: str | None = None


class AgentSession(abc.ABC):
    """A live conversation with an agent.

    ``prompt`` runs one turn and returns its stop reason (``end_turn``, ``cancelled``, ``error``,
    ...) when the turn ends. While it runs, the runtime calls ``self.emit(event)`` for every
    normalized event; ``events()`` yields them in order. The SessionService emits
    ``user_message`` and ``turn_end`` into the same stream, so ordering is exact. Subclasses
    must call ``super().__init__(session_id)`` and ``self.end_events()`` from ``close``.
    """

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self._events: asyncio.Queue[SessionEvent | None] = asyncio.Queue()

    def emit(self, event: SessionEvent) -> None:
        self._events.put_nowait(event)

    def end_events(self) -> None:
        self._events.put_nowait(None)

    async def events(self) -> AsyncIterator[SessionEvent]:
        """Async iterator of events; it ends after ``end_events``."""
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event

    @property
    def alive(self) -> bool:
        """False once the agent process has ended by itself (not through ``close``).

        A turn that fails while the session is alive is an ordinary failure; one that fails
        because the process died leaves the session unusable until the agent is restarted.
        """
        return True

    async def wait_exit(self) -> None:
        """Return when the agent process ends by itself. The default never returns."""
        await asyncio.Event().wait()

    # ---- subagents (PLAN.md 11.4); optional, the defaults say "not possible"

    async def cancel_subagent(self, ref: str) -> bool:
        """Stop the subagent ``ref`` by itself. False when the runtime cannot (then only the
        parent can be asked to stop it)."""
        return False

    async def message_subagent(self, ref: str, text: str) -> bool:
        """Send ``text`` to the running subagent ``ref`` directly. False when there is no
        direct path (Claude over ACP has none); the host then relays through the parent."""
        return False

    async def steer(self, text: str) -> bool:
        """Inject ``text`` into the parent's running turn. True when the agent took it; False
        when no turn runs or the agent cannot be steered (the host queues a prompt instead)."""
        return False

    # ---- model and effort (PLAN.md 11.11); optional

    def model_report(self) -> ModelReport | None:
        """The models and effort stages the session reported, or None when it reports none."""
        return None

    async def set_model(self, model: str | None, effort: str | None) -> bool:
        """Switch the running session to ``model`` and ``effort`` (None: the CLI default).
        False when that is not possible live; the values then apply at the next start."""
        return False

    async def set_plan(self, on: bool) -> bool:
        """Enter (``on``) or leave the CLI's plan mode in the running session. False when the
        session cannot; ``AgentOptions.plan_mode`` then applies at the next start."""
        return False

    # ---- slash commands; optional

    def slash_commands(self) -> list[SlashCommand]:
        """The commands the CLI announced for this session, empty while it announced none."""
        return []

    @abc.abstractmethod
    async def prompt(self, text: str) -> str: ...

    @abc.abstractmethod
    async def cancel(self) -> None: ...

    @abc.abstractmethod
    async def respond_permission(self, request_id: str, choice: str) -> None: ...

    @abc.abstractmethod
    async def compact(self) -> None: ...

    @abc.abstractmethod
    async def close(self) -> None: ...


class AgentRuntime(abc.ABC):
    name: str

    @abc.abstractmethod
    def describe(self) -> RuntimeInfo: ...

    @abc.abstractmethod
    async def create(self, agent: AgentNode) -> str:
        """Create the backend object and return ``runtime_ref``. Called on first start."""

    @abc.abstractmethod
    async def start(self, agent: AgentNode) -> None: ...

    @abc.abstractmethod
    async def stop(self, agent: AgentNode) -> None: ...

    @abc.abstractmethod
    async def delete(self, agent: AgentNode) -> None: ...

    @abc.abstractmethod
    async def status(self, agent: AgentNode) -> RuntimeStatus: ...

    @abc.abstractmethod
    def mailbox_dir(self, agent: AgentNode) -> Path:
        """Host path of the agent's mailbox (PLAN.md 4.1)."""

    @abc.abstractmethod
    def workspace_dir(self, agent: AgentNode) -> Path:
        """Host path of the agent's workspace."""

    @abc.abstractmethod
    def agent_paths(self, agent: AgentNode) -> AgentPaths: ...

    @abc.abstractmethod
    async def install_instructions(self, agent: AgentNode, text: str) -> None:
        """Write the instructions where the agent CLI reads them. The target lies in a
        directory the agent can write: never follow a path there from the host (PLAN.md 7.1)."""

    async def pending_setup(self, agent: AgentNode) -> list[SetupStep]:
        """Changes the user must confirm before ``agent`` can start (default: none)."""
        return []

    async def apply_setup(self, agent: AgentNode, confirmed: list[str]) -> list[SetupStep]:
        """Apply the confirmed steps; returns the steps still pending."""
        return await self.pending_setup(agent)

    @abc.abstractmethod
    async def embed(
        self,
        agent: AgentNode,
        source: Path,
        mode: Literal["copy", "link"],
        *,
        destination: str | None = None,
        run: str = "",
    ) -> EmbedResult:
        """Place a staged copy (``copy``) or expose a host path read-only (``link``; links
        are always read-only, PLAN.md 7.1). A copy goes to ``destination`` (normalised by
        ``files.destination``: ``~/...`` or ``/workspace/...``; a tree is merged into it),
        else below ``/workspace/embedded/``; then ``run`` runs there in the agent's
        environment."""

    async def shared_paths(self, agent: AgentNode) -> list[str]:
        """Paths (``~/...``) every agent of this runtime shares, where no copy may go."""
        return []

    @abc.abstractmethod
    async def remove_embed(self, agent: AgentNode, target_path: str) -> None: ...

    @abc.abstractmethod
    async def open_session(self, agent: AgentNode, resume: str | None) -> AgentSession: ...
