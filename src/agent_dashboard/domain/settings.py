"""Dashboard-wide settings and their per-project overrides.

Every project inherits ``Settings``; a value set in its ``SettingsOverrides`` wins. A project
without an override follows later changes of the dashboard-wide value. Values for new agents are
copied into the agent when it is created; from then on the agent's own setting counts.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, Field

from agent_dashboard.domain.base import DomainModel

# A smaller limit would compact after nearly every turn.
MIN_AUTOCOMPACT_TOKENS = 10_000


def _check_tokens(value: int) -> int:
    if value and value < MIN_AUTOCOMPACT_TOKENS:
        raise ValueError(f"must be 0 (off) or at least {MIN_AUTOCOMPACT_TOKENS}")
    return value


Tokens = Annotated[int, Field(ge=0, le=100_000_000), AfterValidator(_check_tokens)]


Cli = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")]


class Settings(DomainModel):
    # Every agent is compacted at the end of a turn once its reported context reaches this many
    # tokens, whatever its own auto-compaction settings say; 0 turns the limit off.
    autocompact_tokens: Tokens = 200_000
    # New agents run their CLI without tool approvals.
    unrestricted: bool = False
    # CLI, model and effort of new agents that name none (model and effort null: the CLI's).
    agent_cli: Cli = "claude"
    model: str | None = None
    effort: str | None = None
    # Guidance every agent of every project gets in its instructions, whatever its CLI or
    # vendor (PLAN.md 9.8). A project adds its own (``Project.guidance``); neither replaces
    # the other.
    guidance: str = Field("", max_length=20_000)


class SettingsOverrides(DomainModel):
    """A project's own values; null inherits. ``model`` and ``effort`` belong to ``agent_cli``:
    they count only when the project sets its own ``agent_cli``."""

    autocompact_tokens: Tokens | None = None
    unrestricted: bool | None = None
    agent_cli: Cli | None = None
    model: str | None = None
    effort: str | None = None

    def apply(self, base: Settings) -> Settings:
        own = {
            k: v
            for k in ("autocompact_tokens", "unrestricted")
            if (v := getattr(self, k)) is not None
        }
        if self.agent_cli is not None:
            own |= {"agent_cli": self.agent_cli, "model": self.model, "effort": self.effort}
        return base.model_copy(update=own)
