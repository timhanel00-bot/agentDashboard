"""terok's credential vault: its lock state, and unlocking it in a terminal (PLAN.md 9.7).

The passphrase never passes through the dashboard. ``unlock`` opens a terminal window on the
user's desktop running the fixed command ``terok vault unlock``; the user types the passphrase
into terok there. The dashboard only reads ``terok vault status --json`` (read only, about a
second) to notice the result. Two seams, replaced by tests: ``read_status`` and
``open_terminal``.

Events: ``terok.vault`` (a ``VaultStatus``) whenever the state, or the watch after an unlock
request, changes. When the vault turns unlocked, agents whose start failed on the locked vault
are put back to ``stopped`` (``created`` if they never had a task), their vault attention items
are resolved, and their ids are listed in ``cleared``: the UI offers to start them again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from agent_dashboard.domain.base import DomainModel
from agent_dashboard.events import now_iso
from agent_dashboard.runtime.base import RuntimeFailure
from agent_dashboard.runtime.terok.cli import find_terok_python, terok_command
from agent_dashboard.runtime.terok.runtime import VAULT_LOCKED

log = logging.getLogger(__name__)

UNLOCK_COMMAND = "terok vault unlock"
EVENT = "terok.vault"
WATCH_S = 2.0  # polling while the unlock terminal is open
WATCH_LIMIT_S = 900.0  # give up watching after this (the user can still press Check)
POLL_S = 60.0  # background check while locked (an unlock in the user's own terminal)
STATUS_TIMEOUT_S = 20.0

VaultState = Literal["locked", "unlocked", "unknown"]


class VaultStatus(DomainModel):
    state: VaultState = "unknown"
    detail: str = ""
    # The command the user runs in a terminal when the dashboard cannot open one.
    command: str = UNLOCK_COMMAND
    # An unlock terminal was opened and the dashboard is watching for the vault to open.
    waiting: bool = False
    checked_at: str | None = None
    # Agents whose vault failure was just cleared: offer to start them again.
    cleared: list[str] = []


class TerminalUnavailable(Exception):
    """No terminal window can be opened; the message says why."""


def terok_launcher() -> str | None:
    """The dashboard's own terok (``install``), so the vault it unlocks is the one it uses."""
    python = find_terok_python()
    return terok_command(python) if python is not None else None


async def read_vault_status() -> dict[str, Any]:
    """``terok vault status --json`` (read only)."""
    launcher = terok_launcher()
    if launcher is None:
        raise RuntimeError("terok is not installed (no `terok` on PATH)")
    proc = await asyncio.create_subprocess_exec(
        launcher,
        "vault",
        "status",
        "--json",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=STATUS_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        raise RuntimeError("`terok vault status` timed out") from None
    if proc.returncode:
        text = err.decode(errors="replace").strip() or f"exit status {proc.returncode}"
        raise RuntimeError(f"`terok vault status` failed: {text}")
    return json.loads(out.decode() or "{}")


async def open_unlock_terminal() -> None:
    """Open a GNOME Terminal window running ``terok vault unlock`` (as the bridge does)."""
    await open_terok_terminal(UNLOCK_COMMAND, "Unlock failed.", "vault", "unlock")


async def open_terok_terminal(
    title: str, failure: str, *args: str, done: Path | None = None
) -> None:
    """Run an interactive Terok command in the user's desktop terminal."""
    launcher = terok_launcher()
    if launcher is None:
        raise TerminalUnavailable("terok is not installed (no `terok` on PATH)")
    await open_command_terminal(title, failure, launcher, *args, done=done)


async def open_command_terminal(
    title: str, failure: str, *command: str, done: Path | None = None
) -> None:
    """Run a local command in an interactive desktop terminal; ``done`` is a file that exists
    once it succeeded."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise TerminalUnavailable("the dashboard has no desktop display to open a terminal on")
    terminal = shutil.which("gnome-terminal")
    if terminal is None:
        raise TerminalUnavailable("GNOME Terminal is not installed")
    script = 'done=$1; shift; "$@" && { [ -z "$done" ] || : > "$done"; } '
    script += '|| { printf "\\n%s Press Enter to close. " "$0"; read -r reply; }'
    env = dict(os.environ)
    # A dashboard can outlive the terminal tab it was started from (see the bridge).
    for name in ("GNOME_TERMINAL_SCREEN", "GNOME_TERMINAL_SERVICE"):
        env.pop(name, None)
    proc = await asyncio.create_subprocess_exec(
        terminal,
        "--window",
        "--title",
        title,
        "--",
        "sh",
        "-c",
        script,
        failure,
        str(done or ""),
        *command,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=15)
    except TimeoutError:
        proc.kill()
        raise TerminalUnavailable("GNOME Terminal did not respond") from None
    if proc.returncode:
        text = err.decode(errors="replace").strip()
        raise TerminalUnavailable(text or "GNOME Terminal could not open a window")


class VaultService:
    def __init__(self, services: Any) -> None:
        self.services = services
        self.read_status: Callable[[], Awaitable[dict[str, Any]]] = read_vault_status
        self.open_terminal: Callable[[], Awaitable[None]] = open_unlock_terminal
        self.current = VaultStatus()
        self._watch: asyncio.Task | None = None

    def _publish(self) -> None:
        self.services.bus.publish(EVENT, self.current)

    def _set(self, state: VaultState, detail: str) -> None:
        before = (self.current.state, self.current.waiting)
        cleared = self._clear_failures() if state == "unlocked" else []
        self.current = self.current.model_copy(
            update={"state": state, "detail": detail, "checked_at": now_iso(), "cleared": cleared}
        )
        if before != (state, self.current.waiting) or cleared:
            self._publish()

    async def status(self) -> VaultStatus:
        """Ask terok (read only) and publish a change."""
        try:
            data = await self.read_status()
        except Exception as exc:  # noqa: BLE001 - reported as unknown, never fatal
            self._set("unknown", str(exc))
            return self.current
        locked = bool(data.get("locked"))
        detail = str(data.get("lock_reason") or data.get("db_error") or "") if locked else ""
        self._set("locked" if locked else "unlocked", detail)
        return self.current

    def note_locked(self, message: str) -> None:
        """A start failed on the locked vault: show it without asking terok."""
        if VAULT_LOCKED in message and self.current.state != "locked":
            self._set("locked", "a start failed on the locked vault")

    async def unlock(self) -> VaultStatus:
        """Open the unlock terminal (the user types the passphrase there) and watch."""
        current = await self.status()
        if current.state == "unlocked":
            return current
        try:
            await self.open_terminal()
        except TerminalUnavailable as exc:
            raise RuntimeFailure(
                f"Cannot open a terminal: {exc}. Run `{terok_command()} vault unlock` in a "
                "terminal yourself; the dashboard notices the unlocked vault within a minute."
            ) from None
        self.current = self.current.model_copy(update={"waiting": True, "cleared": []})
        self._publish()
        if self._watch is None or self._watch.done():
            self._watch = asyncio.get_running_loop().create_task(self._watch_unlock())
        return self.current

    async def _watch_unlock(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WATCH_LIMIT_S
        try:
            while loop.time() < deadline:
                await asyncio.sleep(WATCH_S)
                if (await self.status()).state == "unlocked":
                    break
        finally:
            self.current = self.current.model_copy(update={"waiting": False})
            self._publish()

    async def poll_once(self) -> None:
        if self.current.state == "locked" and not self.current.waiting:
            await self.status()

    def stop(self) -> None:
        if self._watch is not None:
            self._watch.cancel()

    def _clear_failures(self) -> list[str]:
        graph = self.services.graph
        cleared = []
        for agent in graph.agents():
            if agent.state != "error" or VAULT_LOCKED not in (agent.error or ""):
                continue
            state = "stopped" if agent.runtime_ref else "created"
            graph.update_agent(agent.id, state=state, error=None)
            cleared.append(agent.id)
            try:
                attention = self.services.get("attention")
            except LookupError:
                continue
            for item in attention.list(open_only=True, agent=agent.id):
                if item.kind == "error" and VAULT_LOCKED in item.summary:
                    attention.resolve(item.id)
        return cleared
