"""The dashboard's own terok: a pinned version in a venv of its own.

terok cannot live in the dashboard's environment (its executor pins another
``agent-client-protocol`` major), and terok ties its setup receipts to the interpreter that ran
``terok setup``. So the dashboard installs ``terok==TEROK_VERSION`` into
``<state dir>/terok`` (``agentDashboard --setup``) and runs agents, ``terok setup`` and
``terok vault unlock`` with that one only.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from agent_dashboard.config import load_config

TEROK_VERSION = "0.10.1"


def terok_home() -> Path:
    return load_config().state_dir / "terok"


def managed_python() -> Path:
    return terok_home() / "bin" / "python"


def managed_command() -> Path:
    return terok_home() / "bin" / "terok"


def installed_version() -> str | None:
    """The terok version in the dashboard's terok venv, None when there is none."""
    for info in sorted(terok_home().glob("lib/python*/site-packages/terok-*.dist-info")):
        version = info.name.removeprefix("terok-").removesuffix(".dist-info")
        if version[:1].isdigit():
            return version
    return None


def install(say: Callable[[str], None] = print) -> Path:
    """Create the terok venv when missing and install the pinned terok into it."""
    home = terok_home()
    if not managed_python().exists():
        say(f"creating {home} with {sys.executable}")
        subprocess.run([sys.executable, "-m", "venv", str(home)], check=True)
    if installed_version() != TEROK_VERSION:
        say(f"installing terok {TEROK_VERSION} into {home}")
        pip = [str(managed_python()), "-m", "pip", "install", "--quiet"]
        subprocess.run([*pip, "--upgrade", "pip"], check=True)
        subprocess.run([*pip, f"terok=={TEROK_VERSION}"], check=True)
    return managed_command()
