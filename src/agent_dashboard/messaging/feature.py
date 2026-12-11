"""Messaging (PLAN.md section 4): mailbox poller, router, wake timer and message endpoints."""

from __future__ import annotations

import asyncio
import codecs
import logging
import mimetypes

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from agent_dashboard.domain.messages import Message
from agent_dashboard.messaging.instructions import network_instructions
from agent_dashboard.messaging.models import Refused, SendRequest
from agent_dashboard.messaging.router import MessageRouter
from agent_dashboard.messaging.wake import WakeScheduler
from agent_dashboard.services import Services, ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["messages"])

POLL_INTERVAL_S = 1.0


def register(services: Services) -> None:
    message_router = MessageRouter(services)
    message_router.attach()
    services.provide("messaging", message_router)
    services.extras["_messaging_wake"] = WakeScheduler(services)
    services.sessions.instruction_providers.append(
        lambda agent: network_instructions(services, agent)
    )


async def poll_outboxes(services: Services) -> None:
    """Read every outbox about once a second; also refresh state.json and run the wake timer."""
    message_router: MessageRouter = services.get("messaging")
    wake: WakeScheduler = services.extras["_messaging_wake"]
    while True:
        try:
            message_router.refresh_states()
            await message_router.poll_once()
            for agent_id in list(message_router.pending_agents()):
                message_router.flush(agent_id)
            wake.tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("messaging poll failed")
        await asyncio.sleep(POLL_INTERVAL_S)


background_tasks = [poll_outboxes]


async def startup(services: Services) -> None:
    message_router: MessageRouter = services.get("messaging")
    try:
        message_router.attachments.sweep()
    except Exception:
        log.exception("sweeping attachments failed")
    try:
        message_router.traffic.backfill()
    except Exception:
        log.exception("counting earlier messages failed")


async def shutdown(services: Services) -> None:
    message_router: MessageRouter = services.get("messaging")
    await message_router.drain()


@router.get("/api/messages", response_model=list[Message])
async def list_messages(
    services: ServicesDep,
    agent: str | None = None,
    channel: str | None = None,
    limit: int = 200,
    before: str | None = None,
    project: str | None = None,
) -> list[Message]:
    message_router: MessageRouter = services.get("messaging")
    return message_router.messages(
        agent=agent, channel=channel, limit=limit, before=before, project=project
    )


@router.post("/api/messages", response_model=Message, status_code=201)
async def send_message(body: SendRequest, services: ServicesDep) -> Message:
    """The user sends: ``target`` is a channel id or name, or an agent or group id or name."""
    message_router: MessageRouter = services.get("messaging")
    try:
        project = services.projects.resolve(body.project)
        return message_router.send("user", body.target, body.body, body.reply_to, project=project)
    except Refused as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/api/projects/{project_id}/traffic", status_code=204)
async def reset_traffic(project_id: str, services: ServicesDep) -> None:
    """Set the message counts of the project's edges back to zero; no message is deleted."""
    message_router: MessageRouter = services.get("messaging")
    message_router.traffic.reset(services.projects.resolve(project_id))


@router.get("/api/messages/{message_id}", response_model=Message)
async def get_message(message_id: str, services: ServicesDep) -> Message:
    message_router: MessageRouter = services.get("messaging")
    return message_router.get(message_id)


# Shown in the browser; anything else is downloaded. Text is always served as plain text, so no
# attachment can run script on the dashboard's origin.
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"}


@router.get("/api/messages/{message_id}/files/{index}")
async def get_attachment(message_id: str, index: int, services: ServicesDep) -> FileResponse:
    """One file of a message (PLAN.md 11.9), opened by the user from the chat or Messages view."""
    message_router: MessageRouter = services.get("messaging")
    message = message_router.get(message_id)
    path = message_router.attachments.host_file(message, index)
    if path is None:
        raise HTTPException(404, "no such file (it may have expired)")
    name = message.attachments[index].name
    guessed = mimetypes.guess_type(name)[0] or ""
    if guessed in INLINE_TYPES:
        media, disposition = guessed, "inline"
    elif guessed.startswith("text/") or (guessed in ("application/json", "") and _is_text(path)):
        media, disposition = "text/plain; charset=utf-8", "inline"
    else:
        media, disposition = "application/octet-stream", "attachment"
    return FileResponse(
        path,
        media_type=media,
        filename=name,
        content_disposition_type=disposition,
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )


def _is_text(path) -> bool:
    with open(path, "rb") as handle:
        head = handle.read(4096)
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return False
    return b"\x00" not in head
