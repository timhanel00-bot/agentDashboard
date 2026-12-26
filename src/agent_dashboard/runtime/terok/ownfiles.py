"""Files an agent keeps only inside its container, such as a checkout in its home folder.

A fresh container starts without them, so they are copied into the agent's workspace first.
Not counted: hidden folders in the home folder (settings and caches; the providers' own are
mounted anyway), installed packages, and temporary files of the programs themselves.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from agent_dashboard import safefs
from agent_dashboard.runtime.base import RuntimeFailure

# The folder (or file) directly below one of these is what gets copied as a whole.
_OWN = re.compile(r"A (/(?:home/[^/]+|root|tmp|opt|srv)/[^/]+)$")
_NOISE = re.compile(
    r"/(?:home/[^/]+|root)/\."
    r"|/tmp/(?:\.|claude-|npm-|node-compile-cache|pip-|uv-|tmp|pytest-of-|v8-compile-cache)"
    r"|.*\.sock$"
)


async def podman(*args: str) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "podman", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except OSError as exc:
        return 127, "", str(exc)
    out, err = await proc.communicate()
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace").strip()


async def own_files(container: str) -> list[str]:
    """What only this container holds; works for a stopped one too."""
    code, out, err = await podman("diff", container)
    if code:
        raise RuntimeFailure(f"could not read what {container} holds: {err}")
    mount_format = "{{range .Mounts}}{{.Destination}}\n{{end}}"
    code, mounts, err = await podman("inspect", "--format", mount_format, container)
    if code:
        raise RuntimeFailure(f"could not read the mounts of {container}: {err}")
    mounted = set(mounts.split())
    found = (m.group(1) for m in map(_OWN.match, out.splitlines()) if m)
    return sorted(p for p in found if p not in mounted and not _NOISE.match(p))


async def save(container: str, paths: list[str], task_dir: Path, workspace: Path) -> str:
    """Copy ``paths`` into a new folder of the workspace; its name there."""
    name = f"from-old-container-{datetime.now():%Y%m%d-%H%M%S}"
    # Beside the workspace, which the agent can write to and plant links in.
    staging = Path(tempfile.mkdtemp(prefix="saving-", dir=task_dir))
    try:
        # Git leaves the folder out of the agent's commits.
        (staging / ".gitignore").write_text("*\n")
        for path in paths:
            target = staging / path.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            code, _, err = await podman("cp", f"{container}:{path}", str(target))
            if code:
                raise RuntimeFailure(f"copying {path} out of {container} failed: {err}")
        staging.chmod(0o755)
        with safefs.dir_fd(workspace) as fd:
            name = safefs.unique_name(fd, name)
            os.rename(staging, name, dst_dir_fd=fd)
    except OSError as exc:
        raise RuntimeFailure(f"saving the files of {container} failed: {exc}") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return name
