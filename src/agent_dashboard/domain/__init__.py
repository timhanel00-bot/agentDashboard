"""Shared pydantic domain models.

Packages add their own models in their own module here (``domain/<topic>.py``) or in their
package, and re-export nothing through this file, so nobody edits it in parallel. Import from the
module: ``from agent_dashboard.domain.graph import AgentNode``.
"""
