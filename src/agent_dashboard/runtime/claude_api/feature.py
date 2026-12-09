"""Claude API credential settings backed by the Terok vault."""

from fastapi import APIRouter, HTTPException

from agent_dashboard.runtime.claude_api.settings import (
    KEY_PATTERN,
    ClaudeApiStatus,
    ClaudeApiUpdate,
)
from agent_dashboard.runtime.terok.cli import TerokError
from agent_dashboard.runtime.terok.feature import _runtime
from agent_dashboard.services import ServicesDep

router = APIRouter(tags=["runtimes"])


def _vault_target(services: ServicesDep, project_id: str | None):
    runtime = _runtime(services)
    if runtime is None or runtime.cli is None:
        raise HTTPException(409, "Terok is unavailable.")
    if project_id is None:
        return runtime.cli, ""
    binding = services.projects.get(project_id).runtime_binding
    if binding.status != "ready" or not binding.target:
        raise HTTPException(409, "Connect the dashboard project to Terok first.")
    return runtime.cli, binding.target


@router.get("/api/runtimes/claude-api/settings", response_model=ClaudeApiStatus)
async def get_settings(services: ServicesDep, project_id: str | None = None) -> ClaudeApiStatus:
    cli, project = _vault_target(services, project_id)
    try:
        return ClaudeApiStatus.model_validate(await cli.call("claude-api-key", "get", project))
    except TerokError as exc:
        raise HTTPException(409, "Could not read the Claude API entry in the Terok vault.") from exc


@router.put("/api/runtimes/claude-api/settings", response_model=ClaudeApiStatus)
async def put_settings(
    body: ClaudeApiUpdate, services: ServicesDep, project_id: str | None = None
) -> ClaudeApiStatus:
    key = body.api_key.strip()
    if key and not KEY_PATTERN.fullmatch(key):
        raise HTTPException(400, "That does not look like an Anthropic API key.")
    cli, project = _vault_target(services, project_id)
    try:
        result = await cli.call("claude-api-key", "put", project, input_data=key.encode())
    except TerokError as exc:
        raise HTTPException(
            409, "Could not update the Claude API key. Check that the Terok vault is unlocked."
        ) from exc
    return ClaudeApiStatus.model_validate(result)
