"""Model and effort over ACP session config options (PLAN.md 11.11).

Both adapters publish them as ``select`` config options in the answer to ``session/new``
(``session/resume``, ``session/load``), in ``config_option_update`` notifications and in the
answer to ``session/set_config_option``:

* claude-agent-acp: ids ``model`` (category ``model``) and ``effort`` (``thought_level``); its
  ``default`` value is the CLI default. A model value may be an alias (``opus``) or a model id
  the picker does not list; the CLI decides. It also takes ``configOptions`` on the setup
  requests (``sessionCapabilities.options``) and skips an entry it refuses.
* codex-acp 0.16 (source read, not run): ids ``model`` (``model``) and ``reasoning_effort``
  (``thought_level``); no ``default`` value and no ``configOptions`` on setup, so the session
  sets them with ``session/set_config_option`` after it opened.

The options are found by category first, then by these ids.
"""

from __future__ import annotations

from typing import Any

from agent_dashboard.runtime.base import ModelOption, ModelReport

MODEL_IDS = ("model",)
EFFORT_IDS = ("effort", "reasoning_effort")
# The value claude-agent-acp uses for "the CLI decides" in both options.
DEFAULT_VALUE = "default"


def find_option(options: list[Any], category: str, ids: tuple[str, ...]) -> Any | None:
    """The ``select`` option of ``category`` (else the first with one of ``ids``)."""
    selects = [o for o in options if getattr(o, "type", None) == "select"]
    for option in selects:
        if getattr(option, "category", None) == category:
            return option
    return next((o for o in selects if getattr(o, "id", None) in ids), None)


def model_option(options: list[Any]) -> Any | None:
    return find_option(options, "model", MODEL_IDS)


def effort_option(options: list[Any]) -> Any | None:
    return find_option(options, "thought_level", EFFORT_IDS)


def values(option: Any) -> list[tuple[str, str]]:
    """``(value, name)`` of every entry of a select option, groups flattened."""
    found: list[tuple[str, str]] = []
    for entry in getattr(option, "options", None) or []:
        for item in getattr(entry, "options", None) or [entry]:
            found.append((item.value, item.name))
    return found


def offers(option: Any, value: str) -> bool:
    return any(v == value for v, _ in values(option))


def report(options: list[Any]) -> ModelReport | None:
    """The models and the current model's effort stages, without the ``default`` rows."""
    model = model_option(options)
    effort = effort_option(options)
    if model is None and effort is None:
        return None
    return ModelReport(
        models=[ModelOption(id=v, label=n) for v, n in values(model) if v != DEFAULT_VALUE]
        if model is not None
        else [],
        current_model=model.current_value if model is not None else None,
        efforts=[ModelOption(id=v, label=n) for v, n in values(effort) if v != DEFAULT_VALUE]
        if effort is not None
        else [],
        current_effort=effort.current_value if effort is not None else None,
    )


# Plan mode (``planmode``): a ``select`` option that offers this value. claude-agent-acp:
# ``mode`` (category ``mode``, beside the permission modes); opencode: ``mode`` (``build`` or
# ``plan``); codex-acp: ``collaboration_mode`` (``default`` or ``plan``), apart from its
# approval ``mode``. Older adapters may only have session modes (``session/set_mode``).
PLAN = "plan"
PLAN_IDS = ("collaboration_mode", "mode")


def plan_option(options: list[Any]) -> Any | None:
    """The select option that offers plan mode, ``collaboration_mode`` before ``mode``."""
    offering = [
        o
        for o in options
        if getattr(o, "type", None) == "select" and PLAN in [v for v, _ in values(o)]
    ]
    for config_id in PLAN_IDS:
        for option in offering:
            if config_id in (getattr(option, "id", None), getattr(option, "category", None)):
                return option
    return offering[0] if offering else None


def leave_plan_value(option: Any, before: str | None) -> str | None:
    """What leaving plan mode sets: the value before it, else the option's first other one."""
    offered = [v for v, _ in values(option) if v != PLAN]
    if before in offered:
        return before
    return offered[0] if offered else None
