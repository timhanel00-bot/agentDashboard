"""Dashboard-wide settings and their per-project overrides.

Every project inherits ``Settings``; a value set in its ``SettingsOverrides`` wins. A project
without an override follows later changes of the dashboard-wide value. Values for new agents are
copied into the agent when it is created; from then on the agent's own setting counts.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, Field, model_validator

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.domain.thinking import Thinking, level_of

# A smaller limit would compact after nearly every turn.
MIN_AUTOCOMPACT_TOKENS = 10_000


def _check_tokens(value: int) -> int:
    if value and value < MIN_AUTOCOMPACT_TOKENS:
        raise ValueError(f"must be 0 (off) or at least {MIN_AUTOCOMPACT_TOKENS}")
    return value


Tokens = Annotated[int, Field(ge=0, le=100_000_000), AfterValidator(_check_tokens)]


Cli = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")]


def _effort_to_thinking(cls: type, data: Any) -> Any:
    """Stored before the thinking level: ``effort`` was the stage of the CLI's model."""
    if isinstance(data, dict) and "effort" in data:
        data = dict(data)
        effort = data.pop("effort")
        if data.get("thinking") is None:
            data["thinking"] = level_of(effort)
    return data


class Settings(DomainModel):
    # Every agent is compacted at the end of a turn once its reported context reaches this many
    # tokens, whatever its own auto-compaction settings say; 0 turns the limit off.
    autocompact_tokens: Tokens = 200_000
    # New agents run their CLI without tool approvals.
    unrestricted: bool = False
    # Provider and model of the agents that inherit them (model null: the CLI's).
    agent_cli: Cli = "claude"
    model: str | None = None
    # Thinking level of the agents that inherit it, the same for every vendor
    # (``modelcatalog.thinking``); null: the CLI's default.
    thinking: Thinking | None = None
    # Guidance every agent of every project gets in its instructions, whatever its CLI or
    # vendor (PLAN.md 9.8). A project adds its own (``Project.guidance``); neither replaces
    # the other.
    guidance: str = Field("", max_length=20_000)

    _effort = model_validator(mode="before")(_effort_to_thinking)


class SettingsOverrides(DomainModel):
    """A project's own values; null inherits. ``model`` belongs to ``agent_cli``: it counts
    only when the project sets its own ``agent_cli``. ``thinking`` counts on its own."""

    autocompact_tokens: Tokens | None = None
    unrestricted: bool | None = None
    agent_cli: Cli | None = None
    model: str | None = None
    thinking: Thinking | None = None

    _effort = model_validator(mode="before")(_effort_to_thinking)

    def apply(self, base: Settings) -> Settings:
        own = {
            k: v
            for k in ("autocompact_tokens", "unrestricted")
            if (v := getattr(self, k)) is not None
        }
        if self.agent_cli is not None:
            own |= {"agent_cli": self.agent_cli, "model": self.model}
        if self.thinking is not None:
            own["thinking"] = self.thinking
        return base.model_copy(update=own)
