"""Capabilities and capability-gated control operations (PLAN.md sections 6.1 and 11.1).

The service ``control`` (``ControlService.handle(agent_id, operation, args)``) is what the
messaging package calls for ``anet ctl``. It raises ``ControlDenied`` or ``ControlError``.
"""

from agent_dashboard.capabilities.registry import CAPABILITIES, ControlDenied, ControlError

__all__ = ["CAPABILITIES", "ControlDenied", "ControlError"]
