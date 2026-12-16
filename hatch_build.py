"""Hatch build hook: build the frontend into ``frontend/dist`` before a wheel is made.

Uses ``npm`` from ``PATH`` when there is one, else the Node.js that the build requirement
``nodejs-wheel-binaries`` brings along: ``pip install .`` and ``pipx install .`` need no
Node.js of their own. An editable install (``make setup``) skips this; ``make setup`` builds the
frontend itself.
"""

from __future__ import annotations

import os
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
        npm(["install", "--no-fund", "--no-audit"], frontend)
        npm(["run", "build"], frontend)
        root = Path(self.root)
        build_data["force_include"].update(
            {
                str(root / "frontend" / "dist"): "agent_dashboard/_data/frontend",
                str(root / "skills"): "agent_dashboard/_data/skills",
                str(root / "presets"): "agent_dashboard/_data/presets",
            }
        )


def npm(args: list[str], cwd: Path) -> None:
    """Run npm: the one on ``PATH``, else the one of ``nodejs-wheel-binaries``."""
    found = shutil.which("npm")
    if found:
        subprocess.run([found, *args], cwd=cwd, check=True)
        return
    try:
        from nodejs_wheel import npm as wheel_npm
        from nodejs_wheel.executable import ROOT_DIR
    except ImportError as exc:
        raise RuntimeError(
            "building agentDashboard's frontend needs npm: install nodejs-wheel-binaries "
            "(pip does so itself for `pip install .`) or Node.js"
        ) from exc
    bin_dir = Path(ROOT_DIR) / "bin"
    # npm's scripts start their tools with `#!/usr/bin/env node`: node must be on PATH too.
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    code = wheel_npm(args, cwd=cwd, env=env)
    if code:
        raise RuntimeError(f"npm {' '.join(args)} failed with exit code {code}")
