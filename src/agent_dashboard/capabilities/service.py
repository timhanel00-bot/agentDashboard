"""The ``control`` service: capability check, argument validation, dispatch and audit."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from agent_dashboard.capabilities import options
from agent_dashboard.capabilities.operations import OPERATIONS, Call, args_summary
from agent_dashboard.capabilities.registry import (
    CHANGE_CAPABILITIES,
    OPTION_OF,
    REQUIRES,
    USER_GRANTED,
    ControlDenied,
    ControlError,
    effective_capabilities,
    is_orchestrator,
)
from agent_dashboard.domain.base import DomainModel
from agent_dashboard.events import now_iso
from agent_dashboard.graph.core import GraphError, NotFound
from agent_dashboard.sessions.service import SessionError
from agent_dashboard.skills.store import SkillError, SkillNotFound

if TYPE_CHECKING:
    from agent_dashboard.services import Services

log = logging.getLogger(__name__)


class AuditEntry(DomainModel):
    id: int
    ts: str
    agent: str
    operation: str
    # The arguments as JSON text, truncated to 4000 characters.
    args: str
    # ok, denied or error
    outcome: str
    detail: str


def format_validation(error: ValidationError) -> str:
    parts = []
    for item in error.errors():
        where = ".".join(str(p) for p in item["loc"]) or "arguments"
        if item["type"] == "extra_forbidden":
            parts.append(f"{where}: unknown argument")
        elif item["type"] == "missing":
            parts.append(f"{where}: required")
        else:
            parts.append(f"{where}: {item['msg']}")
    return "; ".join(parts)


class ControlService:
    def __init__(self, services: Services) -> None:
        self.services = services

    async def handle(self, agent_id: str, operation: str, args: Any) -> dict[str, Any]:
        """Run one control request for ``agent_id``. Raises ControlDenied or ControlError."""
        raw = args if isinstance(args, dict) else {"_raw": args}
        try:
            result = await self._run(agent_id, operation, args)
        except ControlDenied as exc:
            self._audit(agent_id, operation, raw, "denied", str(exc))
            raise
        except ControlError as exc:
            self._audit(agent_id, operation, raw, "error", str(exc))
            raise
        self._audit(agent_id, operation, raw, "ok", "")
        return result

    async def _run(self, agent_id: str, operation: str, args: Any) -> dict[str, Any]:
        try:
            caller = self.services.graph.get_agent(agent_id)
        except (NotFound, GraphError):
            raise ControlDenied(f"unknown caller {agent_id!r}") from None
        if not isinstance(operation, str) or operation not in OPERATIONS:
            raise ControlError(
                f"unknown operation {operation!r}; run `anet ctl control.list` for yours"
            )
        op = OPERATIONS[operation]
        if op.capability is not None and op.capability not in effective_capabilities(caller):
            if op.capability == "repos.publish" and is_orchestrator(caller):
                raise ControlDenied("top-level managers cannot publish; ask the RepoController")
            if caller.options.role == "coordinator" and op.capability in CHANGE_CAPABILITIES:
                raise ControlDenied(
                    f"{operation} changes the network, and you are a coordinator: you may "
                    "message every node in your scope, but you cannot create, edit or delete "
                    "anything. Ask a manager in your scope or the user (anet blocker)."
                )
            needed = REQUIRES.get(op.capability)
            if needed and op.capability in caller.capabilities:
                raise ControlDenied(
                    f"{operation} needs {op.capability} together with {needed}, which you do "
                    "not hold. If the task needs it, raise a blocker for the user."
                )
            if op.capability in USER_GRANTED:
                raise ControlDenied(
                    f"{operation} needs the capability {op.capability}, which only the user "
                    "grants (your settings, Capabilities). If the task needs it, raise a blocker "
                    "for the user."
                )
            base = OPTION_OF.get(op.capability)
            if base in effective_capabilities(caller):
                told = options.ask_for(self.services, caller, op.capability)
                raise ControlDenied(f"{operation}: {told}")
            raise ControlDenied(
                f"{operation} needs the capability {op.capability}, which you do not hold. "
                "If the task needs it, raise a blocker for the user."
            )
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise ControlError(f"{operation}: arguments must be a JSON object")
        try:
            parsed = op.args.model_validate(args)
        except ValidationError as exc:
            usage = ", ".join(
                f"{name}{'' if spec['required'] else '?'}"
                for name, spec in op.usage(caller)["args"].items()
            )
            raise ControlError(
                f"{operation}: invalid arguments: {format_validation(exc)}. "
                f"Arguments: {{{usage}}} (? = optional)"
            ) from None
        try:
            return await op.handler(Call(self.services, caller), parsed)
        except (ControlDenied, ControlError):
            raise
        except (NotFound, SkillNotFound) as exc:
            raise ControlError(f"{operation}: {str(exc).strip(chr(39))}") from None
        except (GraphError, SessionError, SkillError, ValueError) as exc:
            raise ControlError(f"{operation}: {exc}") from None
        except Exception as exc:
            log.exception("control %s by %s failed", operation, agent_id)
            raise ControlError(f"{operation}: internal error ({type(exc).__name__})") from None

    def _audit(self, agent: str, operation: Any, args: Any, outcome: str, detail: str) -> None:
        ts = now_iso()
        op = str(operation)[:100]
        try:
            text = args_summary(args)
        except (TypeError, ValueError):
            text = repr(args)[:4000]
        cursor = self.services.store.execute(
            "INSERT INTO control_audit(ts, agent, operation, args, outcome, detail) "
            "VALUES(?,?,?,?,?,?)",
            [ts, agent, op, text, outcome, detail[:2000]],
        )
        entry = AuditEntry(
            id=cursor.lastrowid or 0,
            ts=ts,
            agent=agent,
            operation=op,
            args=text,
            outcome=outcome,
            detail=detail[:2000],
        )
        self.services.bus.publish("control.audit", entry)

    def audit(
        self, agent: str | None = None, outcome: str | None = None, limit: int = 200
    ) -> list[AuditEntry]:
        sql = "SELECT * FROM control_audit"
        where, params = [], []
        if agent:
            where.append("agent=?")
            params.append(agent)
        if outcome:
            where.append("outcome=?")
            params.append(outcome)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        return [AuditEntry(**dict(row)) for row in self.services.store.query(sql, params)]
