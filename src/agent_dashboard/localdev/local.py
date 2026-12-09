"""Agent workspaces and local repos, read without running git in them.

An agent's workspace is written by the agent. Running git there on the host would honour the
agent's ``.git/config`` (``core.fsmonitor``, filters, hooks, ...), so the dashboard only reads
files: ``HEAD`` for the branch and the config text for settings that would run a program when
an IDE (or the user) runs git in it. Such a workspace is not opened.

Local repos are the user's own checkouts. Matching one to a dashboard repo compares remote URLs
from ``.git/config`` (normalised to ``host/path``), also read as text.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from agent_dashboard.repos.ci import CiError, forge_project

MAX_DEPTH = 3
SKIP_DIRS = {"node_modules", "build", ".cache", "__pycache__", ".venv", "venv", ".git"}
# Settings in a repo config that make git (or an IDE running git) start a program.
RISKY_KEYS = re.compile(
    r"^\s*(fsmonitor|hookspath|sshcommand|editor|pager|askpass|gitproxy|textconv|"
    r"clean|smudge|process|command|helper|cmd|driver|program|external)\s*=",
    re.IGNORECASE,
)
RISKY_SECTIONS = re.compile(r"^\s*\[\s*(include|includeif)\b", re.IGNORECASE)


def _read(path: Path, limit: int = 256 * 1024) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        return handle.read(limit).decode("utf-8", "replace")


def _git_dir(folder: Path) -> Path | None:
    dot = folder / ".git"
    if dot.is_dir() and not dot.is_symlink():
        return dot
    return None


def head_of(folder: Path) -> dict[str, str | None]:
    git_dir = _git_dir(folder)
    text = (_read(git_dir / "HEAD") or "").strip() if git_dir else ""
    if text.startswith("ref: refs/heads/"):
        return {"branch": text.removeprefix("ref: refs/heads/"), "sha": None}
    return {"branch": None, "sha": text[:40] or None}


def risks(folder: Path) -> list[str]:
    """Why opening this repo in an IDE could run a program the agent chose (empty: none)."""
    found: list[str] = []
    git_dir = _git_dir(folder)
    if git_dir is None:
        if (folder / ".git").exists():
            found.append(".git is a file or link (a worktree or redirect); not checked")
        return found
    config = _read(git_dir / "config") or ""
    for line in config.splitlines():
        if RISKY_KEYS.match(line) or RISKY_SECTIONS.match(line):
            found.append(f".git/config: {line.strip()[:120]}")
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        for hook in sorted(hooks.iterdir()):
            if not hook.name.endswith(".sample") and hook.is_file():
                found.append(f".git/hooks/{hook.name}")
    return found


def workspace_repos(workspace: Path) -> list[dict]:
    """Git repos in an agent's workspace (the root and up to three levels down), no links."""
    out: list[dict] = []
    if not workspace.is_dir():
        return out

    def walk(folder: Path, depth: int) -> None:
        if (folder / ".git").exists() or (folder / ".git").is_symlink():
            rel = folder.relative_to(workspace).as_posix()
            out.append(
                {"path": rel if rel != "." else "", **head_of(folder), "risks": risks(folder)}
            )
        if depth >= MAX_DEPTH:
            return
        try:
            children = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for entry in children:
            if entry.is_dir(follow_symlinks=False) and entry.name not in SKIP_DIRS:
                walk(Path(entry.path), depth + 1)

    walk(workspace, 0)
    return out


def inside(workspace: Path, rel: str) -> Path:
    """``workspace/rel``, refusing ``..``, absolute paths and links on the way."""
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise ValueError(f"invalid path {rel!r}")
    folder = workspace
    for part in Path(rel).parts:
        folder = folder / part
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError(f"{rel!r} is not a folder of the workspace")
    return folder


# ---------------------------------------------------------------------- local repos


def normalise(url: str) -> str | None:
    if url.startswith("/") or url.startswith("file://"):
        return str(Path(url.removeprefix("file://")).resolve()).removesuffix(".git")
    try:
        host, path = forge_project(url)
    except CiError:
        return None
    return f"{host.lower()}/{path.lower()}"


def remote_urls(folder: Path) -> list[str]:
    git_dir = _git_dir(folder)
    config = _read(git_dir / "config") if git_dir else None
    return re.findall(r"^\s*url\s*=\s*(\S+)", config or "", re.MULTILINE)


def search_roots() -> list[Path]:
    env = os.environ.get("AGENT_DASHBOARD_LOCAL_ROOTS")
    if env:
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    home = Path.home()
    return [home / d for d in ("workspace", "src", "code", "projects", "repos", "git")] + [home]


def candidates(url: str, name: str) -> list[dict]:
    """Local checkouts of the repo: ``exact`` (a remote is the repo's URL) before ``name``
    (only the last path part matches, e.g. a fork)."""
    want = normalise(url)
    want_name = (want or name).rsplit("/", 1)[-1]
    seen: set[Path] = set()
    found: list[dict] = []

    def check(folder: Path) -> None:
        if folder in seen or _git_dir(folder) is None:
            return
        seen.add(folder)
        remotes = [normalise(u) for u in remote_urls(folder)]
        if want and want in remotes:
            found.append({"path": str(folder), "match": "exact"})
        elif any(r and r.rsplit("/", 1)[-1] == want_name for r in remotes):
            found.append({"path": str(folder), "match": "name"})

    def walk(folder: Path, depth: int) -> None:
        check(folder)
        if depth >= 2 or _git_dir(folder) is not None:
            return
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith(".") or entry.name in SKIP_DIRS:
                continue
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path), depth + 1)

    for root in search_roots():
        if root.is_dir():
            walk(root, 0 if root != Path.home() else 1)
    found.sort(key=lambda c: (c["match"] != "exact", c["path"]))
    return found


def check_local(path: str) -> Path:
    folder = Path(path).expanduser()
    if not folder.is_absolute():
        raise ValueError("the local repo path must be absolute")
    if not (folder / ".git").exists():
        raise ValueError(f"{folder} is not a git checkout (no .git)")
    return folder
