"""Hatch build hook: build the frontend into ``frontend/dist`` before a wheel is made.

``pip install .`` (or a wheel build) needs Node.js and npm; an editable install
(``make setup``) skips this, ``make setup`` builds the frontend itself.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class FrontendBuild(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        if version == "editable":
            return
        frontend = Path(self.root) / "frontend"
        npm = shutil.which("npm")
        if npm is None:
            raise RuntimeError(
                "building agentDashboard needs Node.js and npm for its frontend "
                "(conda: micromamba install -c conda-forge nodejs; apt: nodejs npm)"
            )
        subprocess.run([npm, "install", "--no-fund", "--no-audit"], cwd=frontend, check=True)
        subprocess.run([npm, "run", "build"], cwd=frontend, check=True)
        root = Path(self.root)
        build_data["force_include"].update(
            {
                str(root / "frontend" / "dist"): "agent_dashboard/_data/frontend",
                str(root / "skills"): "agent_dashboard/_data/skills",
                str(root / "presets"): "agent_dashboard/_data/presets",
            }
        )
