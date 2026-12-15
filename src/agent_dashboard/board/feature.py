"""Tasks board feature (PLAN.md 11.17): service ``board``, its HTTP API and the ``board.*``
control operations."""

from __future__ import annotations

import re
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute

from agent_dashboard.board import operations  # noqa: F401 - registers the control operations
from agent_dashboard.board.models import (
    AssignRequest,
    Board,
    CleanupRequest,
    CloseRequest,
    JoinedRequest,
    LogPage,
    TaskCleaned,
    TaskCreate,
    TaskPatch,
    TaskRemoved,
    TaskView,
    TellRequest,
    TrackRequest,
)
from agent_dashboard.board.service import BoardConflict, BoardService, NeedsConfirm
from agent_dashboard.services import Services, ServicesDep


class BoardRoute(APIRoute):
    """A request that does not fit the item's state is 409; one that needs the user's
    agreement is 409 with ``needs_confirm``."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except BoardConflict as exc:
                raise HTTPException(409, str(exc)) from None
            except NeedsConfirm as exc:
                raise HTTPException(409, {"message": str(exc), "needs_confirm": True}) from None

        return route


router = APIRouter(tags=["board"], route_class=BoardRoute)


def board(services: Services) -> BoardService:
    return services.get("board")


def register(services: Services) -> None:
    service = BoardService(services)
    services.provide("board", service)
    service.attach()


@router.get("/api/board", response_model=Board)
async def get_board(services: ServicesDep) -> Board:
    """Every item with its team and metrics, and each project's groups that a to-do can adopt."""
    return board(services).board()


@router.post("/api/board/tasks", response_model=TaskView, status_code=201)
async def create_task(body: TaskCreate, services: ServicesDep) -> TaskView:
    service = board(services)
    view = service.create(
        body.title,
        body.description,
        body.difficulty,
        body.max_agents,
        body.autostart,
        body.priority,
    )
    if body.project is not None:
        view = service.assign(view.id, project=body.project)
    return view


@router.patch("/api/board/tasks/{task_id}", response_model=TaskView)
async def patch_task(task_id: str, body: TaskPatch, services: ServicesDep) -> TaskView:
    return board(services).patch(task_id, body.model_dump(exclude_unset=True))


@router.delete("/api/board/tasks/{task_id}", response_model=TaskRemoved)
async def delete_task(
    task_id: str, services: ServicesDep, delete_group: bool = False, confirm: bool = False
) -> TaskRemoved:
    """With ``delete_group`` also the group with everything inside it, after a 409 with
    ``needs_confirm`` that names the number of agents."""
    removed = await board(services).delete(task_id, delete_group, confirm)
    return TaskRemoved(id=task_id, removed=removed)


@router.post("/api/board/tasks/{task_id}/assign", response_model=TaskView)
async def assign_task(task_id: str, body: AssignRequest, services: ServicesDep) -> TaskView:
    """To a project (a new group is created there) or to an existing group (adopted)."""
    return board(services).assign(task_id, project=body.project, group=body.group)


@router.post("/api/board/tasks/{task_id}/unassign", response_model=TaskView)
async def unassign_task(task_id: str, services: ServicesDep) -> TaskView:
    return board(services).unassign(task_id)


@router.post("/api/board/tasks/{task_id}/start", response_model=TaskView)
async def start_task(task_id: str, services: ServicesDep) -> TaskView:
    return board(services).start(task_id)


@router.post("/api/board/tasks/{task_id}/joined", response_model=TaskView)
async def task_joined(task_id: str, body: JoinedRequest, services: ServicesDep) -> TaskView:
    """The user created ``agent`` for the item: start the item, or bring the agent in."""
    return board(services).joined(task_id, body.agent)


@router.post("/api/board/tasks/{task_id}/tell", response_model=TaskView)
async def tell_task(task_id: str, body: TellRequest, services: ServicesDep) -> TaskView:
    """A prompt from the user to the item's lead."""
    return board(services).tell(task_id, body.text)


@router.post("/api/board/tasks/{task_id}/close", response_model=TaskView)
async def close_task(task_id: str, body: CloseRequest, services: ServicesDep) -> TaskView:
    return board(services).close(task_id, body.stop_agents)


@router.post("/api/board/tasks/{task_id}/cleanup", response_model=TaskCleaned)
async def cleanup_task(task_id: str, body: CleanupRequest, services: ServicesDep) -> TaskCleaned:
    """Close the item and remove its team: the group with everything inside, the members outside
    it that are in no other open item, and groups left empty. When the team differs from what the
    user was asked about (or nobody asked), 409 with ``needs_confirm`` names what goes."""
    view, removed = await board(services).cleanup(task_id, body.confirm)
    return TaskCleaned(task=view, removed=removed)


@router.post("/api/board/tasks/{task_id}/reopen", response_model=TaskView)
async def reopen_task(task_id: str, services: ServicesDep) -> TaskView:
    return board(services).reopen(task_id)


@router.post("/api/board/tasks/{task_id}/resume", response_model=TaskView)
async def resume_task(task_id: str, services: ServicesDep) -> TaskView:
    """Continue the item: reopen it if it is in review or done, then start its stopped agents."""
    return board(services).resume(task_id)


@router.get("/api/board/log", response_model=LogPage)
async def get_log(
    services: ServicesDep,
    project: str | None = None,
    q: str | None = Query(None, max_length=200, description="regular expression, case ignored"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> LogPage:
    """The log book: finished items, newest completion first, kept after the item and its team
    are gone. ``q`` searches title, description, milestones, team and group."""
    try:
        return board(services).log(project, (q or "").strip() or None, limit, offset)
    except re.error as exc:
        raise HTTPException(400, f"not a regular expression: {exc}") from exc


@router.delete("/api/board/log/{entry_id}", status_code=204)
async def delete_log_entry(entry_id: str, services: ServicesDep) -> Response:
    board(services).forget(entry_id)
    return Response(status_code=204)


@router.post("/api/board/track", response_model=TaskView, status_code=201)
async def track_group(body: TrackRequest, services: ServicesDep) -> TaskView:
    """An item for a group built by hand, so manual work shows on the board too."""
    return board(services).track(body.group)
