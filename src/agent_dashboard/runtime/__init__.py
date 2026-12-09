"""Runtime seam. Each backend lives in ``runtime/<name>/`` and registers itself (see registry)."""

from agent_dashboard.runtime.base import (
    AgentPaths,
    AgentRuntime,
    AgentSession,
    EmbedResult,
    RuntimeFailure,
    RuntimeInfo,
    RuntimeStatus,
    SetupRequired,
    SetupStep,
)
from agent_dashboard.runtime.registry import RuntimeRegistry, UnknownRuntime

__all__ = [
    "AgentPaths",
    "AgentRuntime",
    "AgentSession",
    "EmbedResult",
    "RuntimeFailure",
    "RuntimeInfo",
    "RuntimeRegistry",
    "RuntimeStatus",
    "SetupRequired",
    "SetupStep",
    "UnknownRuntime",
]
