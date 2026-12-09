"""Find and launch the IDE (CLion by default) on this machine.

``AGENT_DASHBOARD_IDE`` overrides the command (split like a shell would, the folder is appended).
Otherwise: ``clion.sh`` or ``clion`` on ``PATH``, the JetBrains Toolbox script, or the newest
``~/programs/clion-*/bin/clion.sh``. The IDE runs detached as the user, with no shell.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path


class IdeError(Exception):
    pass


def _version_key(path: Path) -> tuple:
    parts = path.parents[1].name.split("-")[-1].split(".")
    return tuple(int(p) if p.isdigit() else 0 for p in parts)


def ide_command() -> list[str] | None:
    override = os.environ.get("AGENT_DASHBOARD_IDE", "").strip()
    if override:
        return shlex.split(override)
    for name in ("clion.sh", "clion"):
        found = shutil.which(name)
        if found:
            return [found]
    home = Path.home()
    toolbox = home / ".local/share/JetBrains/Toolbox/scripts/clion"
    if toolbox.is_file():
        return [str(toolbox)]
    installs = sorted(
        (
            p
            for base in ("programs", "opt", ".local/opt")
            for p in home.glob(f"{base}/clion-*/bin/clion.sh")
        ),
        key=_version_key,
    )
    installs += sorted(Path("/opt").glob("clion*/bin/clion.sh"), key=_version_key)
    return [str(installs[-1])] if installs else None


def describe() -> str | None:
    cmd = ide_command()
    return Path(cmd[0]).name if cmd else None


def launch(folder: Path) -> str:
    """Open ``folder`` in the IDE; returns the command name. Never waits for the IDE."""
    cmd = ide_command()
    if not cmd:
        raise IdeError(
            "no CLion found on this machine; put clion.sh on PATH or set AGENT_DASHBOARD_IDE "
            "for the dashboard"
        )
    if not folder.is_dir():
        raise IdeError(f"{folder} is not a folder")
    try:
        subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
            [*cmd, str(folder)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd=str(folder),
        )
    except OSError as exc:
        raise IdeError(f"starting {cmd[0]} failed: {exc}") from None
    return Path(cmd[0]).name
