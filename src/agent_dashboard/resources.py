"""Where the built frontend and the built-in skills and presets are.

From a wheel they are inside the package (``agent_dashboard/_data``); from a checkout (an
editable install, ``make setup``) they are the project's own folders.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_DATA = Path(__file__).resolve().parent / "_data"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

_CHECKOUT = {"frontend": PROJECT_ROOT / "frontend" / "dist"}


def resource(name: str) -> Path:
    """``frontend``, ``skills`` or ``presets``."""
    packaged = PACKAGE_DATA / name
    if packaged.is_dir():
        return packaged
    return _CHECKOUT.get(name, PROJECT_ROOT / name)
