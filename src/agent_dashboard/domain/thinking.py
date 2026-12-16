"""Thinking level: one scale for every vendor (``modelcatalog.thinking`` translates it into the
effort stage of an agent's CLI and model)."""

from __future__ import annotations

from typing import Literal

Thinking = Literal["low", "medium", "high", "xhigh", "max"]
LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
# Stage names of the adapters on one order (Codex ``ultra`` lies above ``max``).
ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
ALIASES = {"extra_high": "xhigh", "extra-high": "xhigh", "x-high": "xhigh", "maximum": "max"}


def level_of(value: str | None) -> str | None:
    """A stored effort or level as a thinking level, null when it is none of them."""
    if not value:
        return None
    value = ALIASES.get(value.lower(), value.lower())
    return value if value in LEVELS else None
