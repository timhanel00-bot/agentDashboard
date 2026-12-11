"""The gateway's way into the task containers: a Unix socket in the client kit (PLAN.md 7.2).

terok's Shield rejects connections from a container to ports of the host, and terok 0.9 does not
turn its own ``localhost:<port>`` grant into a firewall rule. The kit is mounted into the
containers anyway, so the dashboard listens on a socket there and passes every connection on to
the gateway's port, and to nothing else. The gateway checks the client's token as before.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

from .gateway import DEFAULT_PORT, gateway_url

log = logging.getLogger(__name__)
CHUNK = 64 * 1024


def _bind(path: Path) -> socket.socket:
    """A listening socket at ``path``, replacing a stale one. Bound through the folder's file
    descriptor, because a socket path may have only 107 characters."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    folder = os.open(path.parent, os.O_PATH | os.O_DIRECTORY)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(f"/proc/self/fd/{folder}/{path.name}")
        # The container's user is another one for the host. On the host the folders above, which
        # are the user's own, keep others away.
        path.chmod(0o666)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    finally:
        os.close(folder)
    return sock


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(CHUNK):
        writer.write(data)
        await writer.drain()
    writer.write_eof()


async def _pass_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    url = urlsplit(gateway_url())
    gateway: asyncio.StreamWriter | None = None
    try:
        answers, gateway = await asyncio.open_connection(
            url.hostname or "127.0.0.1", url.port or DEFAULT_PORT
        )
        async with asyncio.TaskGroup() as both:
            both.create_task(_copy(reader, gateway))
            both.create_task(_copy(answers, writer))
    except* OSError:  # either side went away; the client sees the closed connection
        pass
    finally:
        for end in (writer, gateway):
            if end is not None:
                end.close()


async def serve(path: Path) -> None:
    """Pass connections on until cancelled."""
    try:
        sock = _bind(path)
    except OSError as exc:
        log.warning("bridges will not work inside containers: %s: %s", path, exc)
        return
    inode = path.stat().st_ino
    server = await asyncio.start_unix_server(_pass_on, sock=sock)
    try:
        await server.serve_forever()
    finally:
        server.close()
        with contextlib.suppress(OSError):
            if path.stat().st_ino == inode:  # not the socket of a dashboard started meanwhile
                path.unlink()
