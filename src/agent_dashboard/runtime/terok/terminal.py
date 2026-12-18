"""Interactive commands in a terminal window on the user's desktop (vault unlock, sign-ins,
shells in containers).

The terminal is ``AGENT_DASHBOARD_TERMINAL``, else ``$TERMINAL``, else the first installed one
of ``KNOWN``. A known name gets its own way of taking a title and a command; any other value is
a command prefix (``footclient``, ``tilix -e``), a single word gets ``-e``. The command always
runs under ``sh``, whatever the user's login shell (bash, fish, ...).
"""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
from collections.abc import Callable

# How a terminal opens a window with ``title`` that runs the argv appended to the result.
Prefix = Callable[[str, str], list[str]]
KNOWN: dict[str, Prefix] = {
    "gnome-terminal": lambda t, title: [t, "--window", "--title", title, "--"],
    "ptyxis": lambda t, title: [t, "--new-window", "--"],
    "kgx": lambda t, title: [t, "--title", title, "--"],
    "konsole": lambda t, title: [t, "-p", f"tabtitle={title}", "-e"],
    "xfce4-terminal": lambda t, title: [t, "--title", title, "-x"],
    "kitty": lambda t, title: [t, "--title", title],
    "ghostty": lambda t, title: [t, f"--title={title}", "-e"],
    "wezterm": lambda t, title: [t, "start", "--"],
    "alacritty": lambda t, title: [t, "--title", title, "-e"],
    "foot": lambda t, title: [t, "--title", title],
    "x-terminal-emulator": lambda t, title: [t, "-e"],
    "xterm": lambda t, title: [t, "-T", title, "-e"],
}
# Hands the window to its server and exits: its exit status is the result. Every other
# terminal runs as long as its window; one still running after START_S opened it.
DETACHES = {"gnome-terminal"}
DETACH_TIMEOUT_S = 15.0
START_S = 3.0
# Shows the error and waits for Enter instead of closing the window on a failure.
SCRIPT = '"$@" || { printf "\\n%s Press Enter to close. " "$0"; read -r reply; }'
_running: set[asyncio.Task] = set()  # reaps terminals whose window is still open


class TerminalUnavailable(Exception):
    """No terminal window can be opened; the message says why."""


def terminal_argv(title: str, env: dict[str, str] | None = None) -> tuple[list[str], str]:
    """The argv prefix that opens a terminal window titled ``title``, and the terminal's name."""
    env = os.environ if env is None else env
    for variable in ("AGENT_DASHBOARD_TERMINAL", "TERMINAL"):
        words = shlex.split(env.get(variable, ""))
        if not words:
            continue
        path = shutil.which(words[0])
        if path is None:
            raise TerminalUnavailable(f"{variable}={env[variable]!r} is not installed")
        name = os.path.basename(words[0])
        if len(words) > 1:
            return [path, *words[1:]], name
        prefix = KNOWN.get(name)
        return (prefix(path, title) if prefix else [path, "-e"]), name
    for name, prefix in KNOWN.items():
        path = shutil.which(name)
        if path is not None:
            return prefix(path, title), name
    raise TerminalUnavailable(
        "no terminal found; set AGENT_DASHBOARD_TERMINAL (for example `kitty` or `tilix -e`)"
    )


async def open_command_terminal(title: str, failure: str, *command: str) -> None:
    """Run a local command in an interactive desktop terminal."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise TerminalUnavailable("the dashboard has no desktop display to open a terminal on")
    prefix, name = terminal_argv(title)
    env = dict(os.environ)
    # A dashboard can outlive the terminal tab it was started from (see the bridge).
    for variable in ("GNOME_TERMINAL_SCREEN", "GNOME_TERMINAL_SERVICE"):
        env.pop(variable, None)
    try:
        proc = await asyncio.create_subprocess_exec(
            *prefix,
            "sh",
            "-c",
            SCRIPT,
            failure,
            *command,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # the window outlives a dashboard restart
        )
    except OSError as exc:
        raise TerminalUnavailable(f"{name} could not start: {exc}") from None
    done = asyncio.ensure_future(proc.communicate())
    detaches = name in DETACHES
    try:
        _, err = await asyncio.wait_for(
            asyncio.shield(done), DETACH_TIMEOUT_S if detaches else START_S
        )
    except TimeoutError:
        if detaches:
            proc.kill()
            raise TerminalUnavailable(f"{name} did not respond") from None
        _running.add(done)  # the window is open; reap the terminal when it closes
        done.add_done_callback(_running.discard)
        return
    if proc.returncode:
        text = err.decode(errors="replace").strip()
        raise TerminalUnavailable(text or f"{name} could not open a window")
