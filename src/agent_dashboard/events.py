"""In-process event bus.

Every event is ``{type, ts, data}``. ``publish`` is synchronous and never blocks, so it can be
called from any code running on the event loop thread. Two ways to consume events:

* ``bus.subscribe(prefix, handler)``: ``handler(event)`` is called for every event whose type
  equals ``prefix`` or starts with ``prefix + "."`` (``"*"`` matches all). Async handlers are
  scheduled as tasks; exceptions are logged and never reach the publisher.
* ``bus.stream()``: an async context manager yielding an ``asyncio.Queue`` of events, used by
  the WebSocket endpoint.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

log = logging.getLogger(__name__)


class Event(BaseModel):
    type: str
    ts: str
    data: Any = None


Handler = Callable[[Event], Any]


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _matches(prefix: str, event_type: str) -> bool:
    return prefix == "*" or event_type == prefix or event_type.startswith(prefix + ".")


class EventBus:
    def __init__(self, queue_size: int = 1000) -> None:
        self._handlers: list[tuple[str, Handler]] = []
        self._queues: set[asyncio.Queue[Event]] = set()
        self._queue_size = queue_size
        self._tasks: set[asyncio.Task] = set()

    def subscribe(self, prefix: str, handler: Handler) -> Callable[[], None]:
        """Register a handler; returns a function that unsubscribes it."""
        entry = (prefix, handler)
        self._handlers.append(entry)
        return lambda: self._handlers.remove(entry) if entry in self._handlers else None

    def publish(self, type: str, data: Any = None) -> Event:
        if isinstance(data, BaseModel):
            data = data.model_dump(mode="json")
        event = Event(type=type, ts=now_iso(), data=data)
        for queue in list(self._queues):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("event queue full, dropping %s for one subscriber", type)
        for prefix, handler in list(self._handlers):
            if not _matches(prefix, type):
                continue
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    task = asyncio.ensure_future(result)
                    self._tasks.add(task)
                    task.add_done_callback(self._task_done)
            except Exception:
                log.exception("event handler for %s failed", type)
        return event

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("async event handler failed", exc_info=task.exception())

    @asynccontextmanager
    async def stream(self) -> AsyncIterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue(self._queue_size)
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)

    async def drain(self) -> None:
        """Wait for scheduled async handlers (tests use this)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
