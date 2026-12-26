"""The only place that runs terok or podman. Tests replace ``TerokCli`` with a fake.

Lifecycle and reads go through ``helper.py`` run with terok's own interpreter (PLAN.md 9.2):
terok's library prints progress and raises ``SystemExit``, so it never runs in our process.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from agent_dashboard.runtime.terok import install

log = logging.getLogger(__name__)

HELPER = Path(__file__).with_name("helper.py")
Progress = Callable[[str], None]


class TerokError(Exception):
    """A terok command failed; the message is terok's own error text."""


def find_terok_python() -> Path | None:
    """The interpreter terok runs with.

    In this order: an empty ``TEROK_PYTHON`` disables terok; ``TEROK_PATH``, the ``terok``
    command to use, with the interpreter of its first line; ``TEROK_PYTHON``, terok's
    interpreter; the terok command ``agentDashboard --setup`` chose and saved; the ``terok`` on
    ``PATH``, again by its first line; the dashboard's own pinned terok (``install``). terok
    ties its setup receipts to the interpreter path that ran ``terok setup``, so the dashboard
    spells it as that ``terok`` command does.
    """
    override = os.environ.get("TEROK_PYTHON")
    if override == "":
        return None
    command = os.environ.get("TEROK_PATH")
    if command:
        return launcher_python(command)
    if override is not None:
        path = Path(override)
        if not path.exists():
            return None
        # The terok command next to it (or on PATH) names the spelling `terok setup` used.
        for spelled in (launcher_python(path.parent / "terok"), launcher_python()):
            if spelled is not None and spelled != path and os.path.samefile(spelled, path):
                return spelled
        return path
    saved = install.saved_command()
    if saved:
        return launcher_python(saved)
    launcher = launcher_python()
    if launcher is not None:
        return launcher
    python = install.managed_python()
    return python if python.exists() else None


def launcher_line(launcher: Path | str | None = None) -> tuple[Path, list[str]] | None:
    """Interpreter and flags that a ``terok`` command (default: on PATH) starts Python with.

    Reads the ``#!`` line pip writes, also its ``#!/bin/sh`` form for interpreter paths too long
    for ``#!`` (``'\'\'\'exec' "<python>" "$0" "$@"`` on the second line).
    """
    launcher = launcher or shutil.which("terok") or shutil.which("terokctl")
    if not launcher or not Path(launcher).is_file():
        return None
    try:
        lines = Path(launcher).read_text(errors="replace").splitlines()[:2]
    except OSError:
        return None
    if not lines or not lines[0].startswith("#!"):
        return None
    words = shlex.split(lines[0][2:])
    if words and words[0] == "/bin/sh" and len(lines) > 1 and lines[1].startswith("'''exec'"):
        words = shlex.split(lines[1][len("'''exec'") :])
        words = [w for w in words if w not in ("$0", "$@")]
    if not words or not Path(words[0]).exists():
        return None
    return Path(words[0]), [w for w in words[1:] if w.startswith("-")]


def launcher_python(launcher: Path | str | None = None) -> Path | None:
    """The interpreter a ``terok`` command (default: on PATH) runs."""
    line = launcher_line(launcher)
    return line[0] if line else None


def python_argv(python: Path) -> list[str]:
    """Start terok's Python exactly as its ``terok`` command does (same flags, so the same
    packages are seen, the user site included or not), plus ``-P``: the helper's folder is not
    put on ``sys.path``, where its modules could shadow terok's."""
    candidates = (
        os.environ.get("TEROK_PATH"),
        install.saved_command(),
        str(python.parent / "terok"),
        shutil.which("terok"),
    )
    for launcher in filter(None, candidates):
        line = launcher_line(launcher)
        if line and line[0] == python:
            return [str(python), *line[1], "-P"]
    return [str(python), "-P"]


CHECK_SCRIPT = (
    "import importlib.metadata as m\n"
    "import terok.lib.api, terok.lib.core.setup\n"
    "print(m.version('terok'))\n"
)


def terok_check(python: Path) -> tuple[str | None, str]:
    """``(terok version, "")`` when terok imports completely the way the dashboard runs it,
    else ``(None, the last error line)`` (e.g. a dependency pip left out of terok's env)."""
    try:
        done = subprocess.run(
            [*python_argv(python), "-c", CHECK_SCRIPT],
            capture_output=True, text=True, timeout=120, check=False, cwd=str(Path.home()),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    if done.returncode == 0:
        return done.stdout.strip(), ""
    lines = done.stderr.strip().splitlines()
    return None, lines[-1] if lines else f"exit code {done.returncode}"


def terok_version(python: Path) -> str | None:
    return terok_check(python)[0]


def terok_command(python: Path | None = None) -> str:
    """The ``terok`` command installed with ``python``, for what the user runs in a terminal."""
    for command in (os.environ.get("TEROK_PATH"), install.saved_command()):
        if command and (python is None or launcher_python(command) == python):
            return command
    python = python or find_terok_python()
    if python is None:
        return str(install.managed_command())
    command = python.parent / "terok"
    return str(command) if command.exists() else "terok"


SETUP_HINT = (
    " terok's own setup is out of date (after a terok update, or when another terok ran its "
    "setup): press Set up terok, or run `{command} setup` in a terminal, then press Start again."
)


def explain(error: str) -> str:
    """terok's error, with what to do when it is one the user fixes in a terminal."""
    if "SetupRequiredError" in error or "Run setup again" in error:
        return error.rstrip() + SETUP_HINT.format(command=terok_command())
    return error


def terok_problem() -> str | None:
    """Why the dashboard cannot run terok, None when it can (or terok is switched off)."""
    override = os.environ.get("TEROK_PYTHON")
    if override == "":
        return None
    command = os.environ.get("TEROK_PATH")
    python = find_terok_python()
    if python is None:
        if command:
            if not Path(command).is_file():
                return f"TEROK_PATH={command} does not exist (it names the `terok` command)"
            return (
                f"TEROK_PATH={command} is not a terok command: its first line names no "
                "existing Python"
            )
        if override is not None:
            return f"TEROK_PYTHON={override} does not exist"
        saved = install.saved_command()
        if saved:
            return (
                f"the terok that `agentDashboard --setup` chose, {saved}, is no longer a terok "
                "command: run `TEROK_PATH=<your terok> agentDashboard --setup` again"
            )
        return (
            "no terok found (no `terok` command on PATH, and the dashboard's own is not "
            "installed): run `agentDashboard --setup`, or start it where your terok is on PATH"
        )
    version, error = terok_check(python)
    if version is None:
        missing_terok = "No module named 'terok" in error
        if not missing_terok and ("ModuleNotFoundError" in error or "ImportError" in error):
            return (
                f"terok in {python} is incomplete ({error}): reinstall it there with its "
                "dependencies (`PYTHONNOUSERSITE=1 pip install --force-reinstall terok`), or use "
                "a pipx terok"
            )
        where = (
            f"TEROK_PATH={command}"
            if command
            else f"TEROK_PYTHON={override}"
            if override is not None
            else str(python)
        )
        return f"{where} cannot import terok: it is not the Python terok is installed in"
    return None


def setup_problem(python: Path | None = None) -> str | None:
    """Why terok's setup does not fit the terok in use, None when it does (or cannot be read).

    terok ties its setup to the Python that ran ``terok setup``: after a terok update, or when
    another terok install ran it last, every start would fail with "Run setup again"."""
    python = python or find_terok_python()
    status = setup_status(python) if python else None
    if status in (None, "ready"):
        return None
    return (
        f"terok's setup is {status} for {terok_command(python)} (after a terok update, or "
        "another terok install ran `terok setup` last): run `agentDashboard --setup`"
    )


SETUP_STATUS_SCRIPT = (
    "from terok.lib.core.setup import check_setup\n"
    "from terok_util.setup import setup_status\n"
    "print(setup_status(check_setup()).value)\n"
)


def setup_status(python: Path) -> str | None:
    """terok's own, read-only view of its setup: ``ready``, ``stale``, ``missing``, ...; None
    when it cannot be read (an older terok without the check)."""
    try:
        done = subprocess.run(
            [*python_argv(python), "-c", SETUP_STATUS_SCRIPT],
            capture_output=True, text=True, timeout=120, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = done.stdout.strip().splitlines()
    return lines[-1] if done.returncode == 0 and lines else None


def version_warning(python: Path | None = None) -> str | None:
    """A note when the terok in use is not the version the dashboard is tested with."""
    python = python or find_terok_python()
    version = terok_version(python) if python else None
    if version and version != install.TEROK_VERSION:
        return (
            f"terok {version} ({python}) is in use; this dashboard is tested with "
            f"{install.TEROK_VERSION}"
        )
    return None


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
            *python_argv(self.python),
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
            raise TerokError(explain(str(payload.get("error") or "unknown terok error")))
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

    def acp_argv(self, container: str, wrapper: str, env: dict[str, str], *args: str) -> list[str]:
        """argv that runs the agent's ACP wrapper in the running container (PLAN.md 9.3).

        ``env`` goes to that exec only; ``AGENT_DASHBOARD_BIN`` (the shared folder's ``bin/``)
        is put first on ``PATH`` so the agent's shell finds ``anet`` without a full path, then
        ``AGENT_DASHBOARD_PROGRAMS`` (current agent programs, ``programs.py``).
        """
        argv = [self.podman, "exec", "-i", "-w", "/workspace"]
        for key, value in env.items():
            argv += ["-e", f"{key}={value}"]
        shim = (
            'PATH="${AGENT_DASHBOARD_BIN:-/nonexistent}:${AGENT_DASHBOARD_PROGRAMS:-/nonexistent}:'
            '$PATH"; export PATH; exec "$0" "$@"'
        )
        return [*argv, container, "sh", "-c", shim, wrapper, *args]
