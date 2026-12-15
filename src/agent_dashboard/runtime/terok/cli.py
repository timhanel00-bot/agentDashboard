"""The only place that runs terok or podman. Tests replace ``TerokCli`` with a fake.

Lifecycle and reads go through ``helper.py`` run with terok's own interpreter (PLAN.md 9.2):
terok's library prints progress and raises ``SystemExit``, so it never runs in our process.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

log = logging.getLogger(__name__)

HELPER = Path(__file__).with_name("helper.py")
Progress = Callable[[str], None]


class TerokError(Exception):
    """A terok command failed; the message is terok's own error text."""


def find_terok_python() -> Path | None:
    """terok's interpreter, from the shebang of the ``terok`` launcher on ``PATH``.

    ``TEROK_PYTHON`` overrides the lookup (and an empty value disables terok).
    """
    override = os.environ.get("TEROK_PYTHON")
    if override is not None:
        path = Path(override)
        return path if override and path.exists() else None
    launcher = shutil.which("terok") or shutil.which("terokctl")
    if not launcher:
        return None
    try:
        first = Path(launcher).read_text(errors="replace").splitlines()[0]
    except (OSError, IndexError):
        return None
    if not first.startswith("#!"):
        return None
    interpreter = first[2:].strip().split()[0]
    path = Path(interpreter)
    return path if path.exists() else None


class TerokCli:
    """Runs the helper and podman as subprocesses; never blocks the event loop."""

    def __init__(
        self,
        python: Path,
        podman: str = "podman",
        timeout: float = 1800,
        helper: Path = HELPER,
    ) -> None:
        self.python = python
        self.helper = helper
        self.podman = podman
        self.timeout = timeout

    async def call(
        self,
        command: str,
        *args: str,
        progress: Progress | None = None,
        input_data: bytes | None = None,
    ) -> Any:
        """Run ``helper.py <command> <args>`` and return its ``result``.

        Every stderr line (terok's progress output) is passed to ``progress``. Raises
        ``TerokError`` with terok's message when the command fails.
        """
        proc = await asyncio.create_subprocess_exec(
            str(self.python),
            "-I",
            str(self.helper),
            command,
            *args,
            stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(Path.home()),
        )
        tail: list[str] = []

        async def pump() -> None:
            assert proc.stderr is not None
            async for raw in proc.stderr:
                line = raw.decode(errors="replace").rstrip()
                if not line:
                    continue
                tail.append(line)
                del tail[:-20]
                if progress:
                    try:
                        progress(line)
                    except Exception:  # noqa: BLE001 - a progress sink must not break the call
                        log.exception("progress callback failed")

        try:
            if proc.stdin is not None and input_data is not None:
                proc.stdin.write(input_data)
                proc.stdin.close()
            stdout, _, _ = await asyncio.wait_for(
                asyncio.gather(proc.stdout.read(), pump(), proc.wait()), self.timeout
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()  # reap it, or its transport outlives the event loop
            raise TerokError(f"terok {command} timed out after {self.timeout:.0f}s") from None
        text = stdout.decode(errors="replace").strip().splitlines()
        try:
            payload = json.loads(text[-1]) if text else None
        except json.JSONDecodeError:
            payload = None
        if not isinstance(payload, dict):
            detail = "; ".join(tail[-3:]) or f"exit code {proc.returncode}"
            raise TerokError(f"terok {command} gave no result: {detail}")
        if not payload.get("ok"):
            raise TerokError(str(payload.get("error") or "unknown terok error"))
        return payload.get("result")

    async def exec(
        self,
        container: str,
        argv: list[str],
        *,
        user: str,
        feed: Callable[[BinaryIO], None] | None = None,
        timeout: float = 120,
    ) -> tuple[int, bytes, bytes]:
        """Run ``argv`` in the running ``container`` as ``user`` (``podman exec``).

        ``feed`` writes the process's stdin from a worker thread (a pipe, so a large tar
        stream never sits in memory or blocks the event loop). Returns (exit code, stdout,
        stderr); stdout and stderr are capped at 4 MiB.
        """
        cmd = [self.podman, "exec", "-i", "--user", user, "-w", "/", container, *argv]
        read_fd, write_fd = os.pipe()
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=read_fd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except BaseException:
            os.close(read_fd)
            os.close(write_fd)
            raise
        os.close(read_fd)

        def write_stdin() -> None:
            with os.fdopen(write_fd, "wb") as handle:
                if feed is not None:
                    try:
                        feed(handle)
                    except BrokenPipeError:
                        pass  # the process ended early; its exit code tells why

        async def capped(stream: asyncio.StreamReader | None) -> bytes:
            data = b""
            while stream is not None and (chunk := await stream.read(65536)):
                if len(data) < 4 * 1024 * 1024:
                    data += chunk
            return data

        writer = asyncio.ensure_future(asyncio.to_thread(write_stdin))
        try:
            out, err, _ = await asyncio.wait_for(
                asyncio.gather(capped(proc.stdout), capped(proc.stderr), proc.wait()), timeout
            )
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise TerokError(f"podman exec in {container} timed out after {timeout:.0f}s") from None
        finally:
            await asyncio.gather(writer, return_exceptions=True)
        return proc.returncode or 0, out, err

    def acp_argv(
        self, container: str, wrapper: str, env: dict[str, str | None], *args: str
    ) -> list[str]:
        """argv that runs the agent's ACP wrapper in the running container (PLAN.md 9.3).

        ``env`` goes to that exec only; ``AGENT_DASHBOARD_BIN`` (the shared folder's ``bin/``)
        is put first on ``PATH`` so the agent's shell finds ``anet`` without a full path. A
        value of None passes the name alone: podman takes the value from its own environment,
        so a secret never shows on a command line.
        """
        argv = [self.podman, "exec", "-i", "-w", "/workspace"]
        for key, value in env.items():
            argv += ["-e", key if value is None else f"{key}={value}"]
        shim = 'PATH="${AGENT_DASHBOARD_BIN:-/nonexistent}:$PATH"; export PATH; exec "$0" "$@"'
        return [*argv, container, "sh", "-c", shim, wrapper, *args]
