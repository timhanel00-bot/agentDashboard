"""What an agent inherits: provider and model, and thinking level, each on its own.

Sources, nearest first: the enclosing groups, the project, the dashboard. An agent with
``model_inherited`` runs the provider and model of the nearest source that sets a provider;
with ``thinking_inherited`` the thinking level of the nearest source that sets one. Its stored
``agent_cli``, ``model`` and ``thinking`` are kept equal to that (``reapply`` rewrites them after
any change of a source), so everything that reads an agent keeps working.

``effort``, what the CLI is sent, always follows from ``thinking`` for the agent's provider and
model (``modelcatalog.thinking.native``): a planner on ``xhigh`` stays on ``xhigh`` when it moves
from one vendor to another. A live session takes new values at its next start.
"""

from __future__ import annotations

from typing import Any

from agent_dashboard.domain.graph import AgentNode, GroupNode
from agent_dashboard.domain.settings import Settings
from agent_dashboard.domain.thinking import level_of
from agent_dashboard.graph.core import GraphState
from agent_dashboard.modelcatalog.catalogue import ModelCatalogue, Vendor
from agent_dashboard.modelcatalog.thinking import native, nearest_level, stages

MODEL = ("agent_cli", "model")
FIELDS = (*MODEL, "thinking", "effort")


def _chain(state: GraphState, parent: str | None) -> list[GroupNode]:
    if parent not in state.nodes:
        return []
    ids = [parent, *state.ancestors(parent)]
    return [g for g in (state.nodes[i] for i in ids) if isinstance(g, GroupNode)]


def inherited(
    state: GraphState, parent: str | None, runtime: str, settings: Settings
) -> dict[str, Any]:
    """``{agent_cli, model, thinking}`` an agent in ``parent`` (null: top level) gets from its
    groups, else from ``settings`` (the project's effective settings)."""
    chain = _chain(state, parent)
    model = next(
        ({"agent_cli": g.agent_cli, "model": g.model} for g in chain if g.agent_cli),
        {"agent_cli": settings.agent_cli, "model": settings.model},
    )
    if model["agent_cli"] == "claude-api" and runtime != "terok":
        model = {"agent_cli": "claude", "model": None}  # needs terok
    thinking = next((g.thinking for g in chain if g.thinking), settings.thinking)
    return {**model, "thinking": thinking}


def catalogue(services: Any) -> ModelCatalogue | None:
    """The model catalogue as ``GET /api/models`` serves it: every provider is a vendor, one
    whose stages no session reported yet with none (its agents get the CLI's default)."""
    try:
        models = services.get("models")
    except LookupError:
        return None
    found = models.catalogue.get()
    known = {v.id for v in found.vendors}
    found.vendors += [
        Vendor(id=p.id, name=p.name) for p in models.providers.all().values() if p.id not in known
    ]
    return found


def effort_of(found: ModelCatalogue | None, agent_cli: str, model: str | None, thinking):
    if thinking is None:
        return None
    return native(found, agent_cli, model, thinking) if found is not None else thinking


def resolve(
    state: GraphState,
    agent: AgentNode,
    settings: Settings,
    found: ModelCatalogue | None,
) -> dict[str, Any]:
    """The values ``agent`` should have now: its own where it keeps them, else inherited."""
    want = inherited(state, agent.parent, agent.runtime, settings)
    values = {k: getattr(agent, k) for k in FIELDS}
    if agent.model_inherited:
        values |= {k: want[k] for k in MODEL}
    if agent.thinking_inherited:
        values["thinking"] = want["thinking"]
    keeps_stage = (
        values["thinking"] is None
        and not agent.thinking_inherited
        and values["effort"] is not None
        and level_of(values["effort"]) is None
    )
    if keeps_stage and found is not None:
        # An own stage outside the scale (Codex ``ultra``) stays while the model offers it; on
        # a model without it the agent takes the nearest level of the scale (ultra: max).
        offered = stages(found, values["agent_cli"], values["model"])
        if offered is not None and values["effort"] not in offered:
            values["thinking"] = nearest_level(values["effort"])
            keeps_stage = False
    if not keeps_stage:
        values["effort"] = effort_of(
            found, values["agent_cli"], values["model"], values["thinking"]
        )
    return values


def reapply(services: Any, project_id: str | None = None) -> list[str]:
    """Rewrite the agents of one project (null: all) whose values moved; their ids."""
    projects = [project_id] if project_id else [p.id for p in services.projects.list()]
    settings = {p: services.settings.for_project(p) for p in projects}
    found = catalogue(services)

    def apply(state: GraphState) -> list[str]:
        changed = []
        for node in state.nodes.values():
            if not isinstance(node, AgentNode) or node.project not in settings:
                continue
            values = resolve(state, node, settings[node.project], found)
            if any(getattr(node, k) != v for k, v in values.items()):
                for key, value in values.items():
                    setattr(node, key, value)
                changed.append(node.id)
        return changed

    return services.graph.mutate(apply)


def settle(services: Any) -> None:
    """Agents stored before inheritance: one that runs what it would inherit inherits it; the
    thinking level comes from its effort where that is on the scale."""
    settings = {p.id: services.settings.for_project(p.id) for p in services.projects.list()}

    def apply(state: GraphState) -> None:
        for node in state.nodes.values():
            if not isinstance(node, AgentNode):
                continue
            base = settings.get(node.project)
            want = inherited(state, node.parent, node.runtime, base) if base else None
            if node.thinking is None and node.thinking_inherited is None:
                node.thinking = level_of(node.effort)
            if node.model_inherited is None:
                node.model_inherited = bool(
                    want and all(getattr(node, k) == want[k] for k in MODEL)
                )
            if node.thinking_inherited is None:
                node.thinking_inherited = bool(want and node.thinking == want["thinking"])

    services.graph.mutate(apply)
