"""Thinking level: one scale for every vendor, translated into the effort stage of the agent's
CLI and model.

The level is what an agent (preset, group, project, dashboard) asks for; it stays when the
provider or model changes. ``native`` picks the stage of that vendor's model that matches it:
the stage of the same name, else the nearest one on the common order, else (stage names this
code does not know) the one at the same relative height. A model without stages gets none.
"""

from __future__ import annotations

from agent_dashboard.domain.thinking import ALIASES, LEVELS, ORDER
from agent_dashboard.modelcatalog.catalogue import ModelCatalogue


def stages(catalogue: ModelCatalogue, vendor_id: str, model: str | None) -> list[str] | None:
    """Stage ids the model accepts, lowest first; null: the vendor is not in the catalogue."""
    vendor = next((v for v in catalogue.vendors if v.id == vendor_id), None)
    if vendor is None:
        return None
    if model is None:
        return [s.id for s in vendor.default_efforts]
    listed = next((m for m in vendor.models if m.id == model), None)
    if listed is not None:
        return [s.id for s in listed.efforts]
    seen: list[str] = []
    for m in vendor.models:
        seen += [s.id for s in m.efforts if s.id not in seen]
    return seen


def native(catalogue: ModelCatalogue, vendor_id: str, model: str | None, level: str | None):
    """The effort stage for ``level`` on this vendor's model; null: the CLI's default."""
    if level is None:
        return None
    offered = stages(catalogue, vendor_id, model)
    if offered is None:
        return level  # a vendor the catalogue does not know: send the level as it is
    if not offered:
        return None
    return pick(offered, level)


def pick(offered: list[str], level: str) -> str | None:
    """The stage of ``offered`` (lowest first) that fits ``level``; null when none is offered."""
    offered = [s for s in offered if s != "default"]
    if not offered:
        return None
    if level in offered:
        return level
    rank = ORDER.index(level)
    known = [(ORDER.index(ALIASES.get(s, s)), s) for s in offered if ALIASES.get(s, s) in ORDER]
    if known:
        # Nearest on the common order; on a tie the lower stage.
        return min(known, key=lambda k: (abs(k[0] - rank), k[0]))[1]
    position = LEVELS.index(level) / (len(LEVELS) - 1)
    return offered[round(position * (len(offered) - 1))]


def nearest_level(stage: str) -> str | None:
    """The level of the scale nearest to a stage outside it (``ultra``: max, ``minimal``: low);
    null for a stage name this code does not know."""
    stage = ALIASES.get(stage, stage)
    if stage not in ORDER:
        return None
    rank = ORDER.index(stage)
    return min(LEVELS, key=lambda level: abs(ORDER.index(level) - rank))
