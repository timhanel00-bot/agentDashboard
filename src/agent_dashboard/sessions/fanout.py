"""Fan-out policy (token economy): parallel helpers only on request from above.

Fan-out is an agent starting helpers that run beside it: a subagent through its CLI's Agent
tool, or a new dashboard agent through ``tasks.spawn``. Every helper re-reads a large context
on each step, so fan-out multiplies token use. It is allowed when the user, or an agent ranked
above the one fanning out (``domain/ranks.py``), asked for it in a prompt or message. Top-level
agents (managers, the orchestrator) building their team with ``tasks.spawn`` are exempt; that is
their job, and so is spawning by an agent whose preset lists what it ``spawns`` (CI fix
briefs Workers): the user sanctioned that fan-out when they wrote the preset. Subagents through
the Agent tool are never exempt this way.

The policy is soft: nothing is refused. A fan-out without a request raises an attention item of
kind ``fanout`` for the user and tells the agent, once per hour at most.

What counts as a request is a heuristic: a prompt or message from the user or a higher rank
that mentions subagents, fanning out, parallel work, or spawning workers or agents. A request
holds for ``GRANT_S`` seconds after it arrived.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from typing import Any

from agent_dashboard.domain.graph import AgentNode
from agent_dashboard.domain.ranks import TIER_NAMES, TOP, rank, sender_rank

log = logging.getLogger(__name__)

USER = "user"
GRANT_S = 3600.0
NOTICE_EVERY_S = 3600.0
REQUEST = re.compile(
    r"fan[\s-]?out|sub-?agents?|in parallel|parallel(?:ly|i[sz]e)|"
    r"spawn\s+(?:\w+\s+){0,2}(?:workers?|agents?|helpers?)|split\s+(?:the\s+)?work",
    re.I,
)


def asks_for_fanout(text: str) -> bool:
    return bool(REQUEST.search(text or ""))


class FanoutPolicy:
    def __init__(self, services: Any, clock: Callable[[], float] = time.time) -> None:
        self.services = services
        self.clock = clock
        # agent -> clock time of the last request to fan out from the user or a higher rank
        self._granted_at: dict[str, float] = {}
        # agent -> clock time of the last notice about an unrequested fan-out
        self._noticed_at: dict[str, float] = {}

    # ------------------------------------------------------------------ requests

    def note(self, agent_id: str, text: str, sender: str) -> bool:
        """Record ``text`` from ``sender`` reaching ``agent_id``; True when it grants fan-out."""
        if not asks_for_fanout(text):
            return False
        state = self.services.graph.load()
        agent = state.nodes.get(agent_id)
        if not isinstance(agent, AgentNode):
            return False
        by = sender_rank(sender, state.nodes, USER)
        if by is None or by <= rank(agent):
            return False
        self._granted_at[agent_id] = self.clock()
        return True

    def on_enqueue(self, entry: Any) -> None:
        """Session hook: the user's own chat prompts count as requests."""
        if getattr(entry, "source", None) == "user":
            self.note(entry.agent, entry.text, USER)

    def granted(self, agent_id: str) -> bool:
        at = self._granted_at.get(agent_id)
        return at is not None and self.clock() - at < GRANT_S

    # ------------------------------------------------------------------ checks

    def check(
        self, agent_id: str, what: str, spawn: bool = False, preset_spawns: bool = False
    ) -> str | None:
        """A fan-out by ``agent_id`` happened (or is about to). Returns a note for the agent
        when it was not requested, and raises an attention item for the user.

        ``spawn``: a ``tasks.spawn`` (exempt for top-level agents); ``preset_spawns``: the
        agent's preset lists the presets it spawns (exempt too)."""
        state = self.services.graph.load()
        agent = state.nodes.get(agent_id)
        if not isinstance(agent, AgentNode):
            return None
        own = rank(agent)
        if (spawn and (own >= TOP or preset_spawns)) or self.granted(agent_id):
            return None
        note = (
            f"Unrequested fan-out: {what}. Start subagents or new agents only when the user or "
            f"a higher-ranked agent asked for parallel work (you are {TIER_NAMES[own]}). Each "
            "helper re-reads a large context on every step. Finish it yourself unless the "
            "parallel work is clearly worth it, and say why in your report."
        )
        now = self.clock()
        last = self._noticed_at.get(agent_id)
        if last is not None and now - last < NOTICE_EVERY_S:
            return note
        self._noticed_at[agent_id] = now
        try:
            attention = self.services.get("attention")
        except LookupError:
            attention = None
        if attention is not None:
            try:
                attention.raise_item(agent_id, "fanout", f"{agent.name}: {what} without a request")
            except Exception:  # noqa: BLE001 - a notice must never break the caller
                log.exception("raising fan-out attention for %s failed", agent_id)
        return note

    def forget(self, agent_id: str) -> None:
        self._granted_at.pop(agent_id, None)
        self._noticed_at.pop(agent_id, None)


def fanout_policy(services: Any) -> FanoutPolicy:
    """The process-wide policy, made and hooked into the session service on first use."""
    policy = services.extras.get("fanout")
    if policy is None:
        policy = FanoutPolicy(services)
        services.extras["fanout"] = policy
        hooks = getattr(services.sessions, "on_enqueue", None)
        if isinstance(hooks, list):
            hooks.append(policy.on_enqueue)
    return policy
