"""The capability table of PLAN.md section 6.1, the roles of 11.6 and the control errors of 11.1.

How capabilities and roles combine (PLAN.md 6.1):

* A manager holds ``MANAGER_CAPABILITIES`` by its role, on top of its own capabilities.
* A coordinator (that is not a manager) never uses ``CHANGE_CAPABILITIES``, even when its own
  list names them: it messages across its scope and changes nothing.
* Everyone else uses exactly the capabilities it holds.
* A capability in ``REQUIRES`` counts only together with its base: agents hand it on like any
  other capability, but it does nothing without the base.
* A *user-granted* capability (``USER_GRANTED``) is off by default. Only the user grants it: no
  agent hands it out, not even one that holds it, and no agent spawns a preset that carries it.
  ``may_hand_out`` is the one question for this.

An orchestrator (a manager at level 0, ``is_orchestrator``) may hand out any capability but the
user-granted ones, and manage agents holding any, so it can create every role but another
level-0 manager. It does not use the capabilities it lacks: the roles it creates do that work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_dashboard.domain.graph import AgentNode

CAPABILITIES: dict[str, str] = {
    "network.read": "List nodes, groups, channels, agent states and attention items.",
    "tasks.spawn": (
        "Create agents from presets and groups, start and stop agents, and delegate a prompt to "
        "them."
    ),
    "channels.manage": "Add and delete edges (message channels) between nodes.",
    "agents.configure": (
        "Change another agent's options, instructions, skills and capabilities "
        "(never its own, and never granting a capability the caller lacks)."
    ),
    "agents.delete": (
        "Delete agents and groups (a group with everything inside); never yourself or a node "
        "that holds more than you."
    ),
    "skills.read": "Read the shared skill repository and its history.",
    "skills.write": "Add and edit skills; every change is a recorded revision.",
    "transcripts.read": "Read other agents' transcripts, event logs and messages.",
    "attention.manage": "List and resolve attention items (blockers, questions, permissions).",
    "tasks.observe": (
        "Note task items and their progress on the Tasks board for the agents in your scope."
    ),
    "repos.manage": (
        "Fetch the repos of your level and below from their forge, ask the host to publish a "
        "branch (the user approves unless the repo allows it), drop handed-in branches, and "
        "hand those repos (and bundles made by repo commands) over to your level and below."
    ),
    "bridges.spawn": (
        "Ask the host to open or close offered compute bridges for agents in your scope, and to "
        "add or remove environments; the user approves every request."
    ),
}

# Capabilities that work only together with another one. Any agent may hand one on that holds
# it (an orchestrator spawns a reporter that observes tasks), but it counts only while its base
# is held: ``tasks.observe`` judges progress from transcripts.
REQUIRES: dict[str, str] = {"tasks.observe": "transcripts.read"}

# Capabilities that only the user grants (module docstring).
USER_GRANTED: frozenset[str] = frozenset({"bridges.spawn"})


# What options.manager implies (PLAN.md 11.6).
MANAGER_CAPABILITIES: frozenset[str] = frozenset(
    {"network.read", "tasks.spawn", "agents.configure", "agents.delete", "channels.manage"}
)
# Capabilities that change the network (agents, groups, channels): a coordinator never uses
# them. ``skills.write`` is not one of them: it edits the skill repository (with history), so a
# coordinator that also runs skill upkeep keeps it when it is granted explicitly.
CHANGE_CAPABILITIES: frozenset[str] = frozenset(
    {"tasks.spawn", "agents.configure", "agents.delete", "channels.manage"}
)


def effective_capabilities(agent: AgentNode) -> set[str]:
    """The capabilities an agent can use: its own, adjusted by its role (module docstring)."""
    held = set(agent.capabilities)
    held -= {cap for cap, base in REQUIRES.items() if base not in held}
    if agent.options.manager:
        return held | MANAGER_CAPABILITIES
    if agent.options.coordinator:
        return held - CHANGE_CAPABILITIES
    return held


def is_orchestrator(agent: AgentNode) -> bool:
    """A manager at level 0 (module docstring)."""
    return agent.options.manager and agent.parent is None


def may_hand_out(agent: AgentNode, capability: str) -> bool:
    """Whether ``agent`` may give ``capability`` to another agent (``agents.configure``, or
    ``tasks.spawn`` of a preset that carries it): never a user-granted one; otherwise what it
    can use itself, or anything when it is the orchestrator (module docstring)."""
    if capability in USER_GRANTED:
        return False
    return capability in effective_capabilities(agent) or is_orchestrator(agent)


class ControlDenied(Exception):  # noqa: N818 - name fixed by PLAN.md 11.1
    """The caller lacks the capability, or a rule of section 6.1 forbids the request."""


class ControlError(Exception):
    """The request is invalid or failed; the message tells the agent what to fix."""
