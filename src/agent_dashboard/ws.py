"""The single WebSocket ``/ws``: every bus event as JSON ``{type, ts, data}``.

The first message is ``{type: "hello", ts, data: {}}``. Clients send nothing (anything sent is
ignored); all commands go through REST.
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from agent_dashboard.events import Event, now_iso

router = APIRouter()


@router.websocket("/ws")
async def events_socket(websocket: WebSocket) -> None:
    services = websocket.app.state.services
    await websocket.accept()
    async with services.bus.stream() as queue:
        await websocket.send_text(Event(type="hello", ts=now_iso(), data={}).model_dump_json())

        async def drain_incoming() -> None:
            while True:
                await websocket.receive_text()

        reader = asyncio.create_task(drain_incoming())
        try:
            while not reader.done():
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
                if getter not in done:
                    getter.cancel()
                    break
                await websocket.send_text(getter.result().model_dump_json())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            reader.cancel()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await reader
