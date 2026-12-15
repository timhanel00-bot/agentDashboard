"""Which host paths the browser may see and hand to agents, and the limits that apply.

The API reads and copies host paths on behalf of a web page, so every path is resolved (all
symlinks followed) before it is checked, and the check is made on the resolved path:

* it must lie under one of the allowed roots (the home directory by default, or the
  ``AGENT_DASHBOARD_FS_ROOTS`` list, separated by ``os.pathsep``), and
* it must not lie under a denied path (credential stores, the app's own state, terok's shared
  config mounts, the computeMCP gateway configuration with its tokens).

Copies are made by ``snapshot_tree`` without following any symlink: links that resolve inside
the copied tree are copied as the file they point to, links that leave the tree refuse the whole
copy, and sockets, FIFOs and devices are skipped.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from agent_dashboard.config import Config

# --------------------------------------------------------------------------- limits

MiB = 1024 * 1024
GiB = 1024 * MiB

# Uploads from the browser (one request may hold a whole dropped folder).
UPLOAD_MAX_REQUEST_BYTES = 1 * GiB
UPLOAD_MAX_FILE_BYTES = 512 * MiB
UPLOAD_MAX_FILES = 5000
# Host paths copied into a workspace (the snapshot taken at embed time).
COPY_MAX_BYTES = 2 * GiB
COPY_MAX_FILES = 100_000
# Applies to uploaded relative paths and to snapshots.
MAX_DEPTH = 32
MAX_NAME_BYTES = 255
# Path picker.
LIST_MAX_ENTRIES = 2000

# Relative to the home directory; resolved before comparison.
DENIED_IN_HOME = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".password-store",
    ".netrc",
    ".pgpass",
    ".git-credentials",
    ".claude",
    ".claude.json",
    ".codex",
    # Every agent CLI's own config and credentials, not only some vendors'.
    ".config/opencode",
    ".local/share/opencode",
    ".local/state/opencode",
    ".vibe",
    ".copilot",
    ".config/github-copilot",
    ".gemini",
    ".config/glab-cli",
    ".config/gh",
    ".config/gcloud",
    ".config/claude",
    ".config/terok-safe-connect",
    ".config/agentDashboard",
    ".local/share/agentDashboard",
    ".local/share/keyrings",
    ".local/share/terok/sandbox-live/mounts",
    ".mozilla",
    ".config/google-chrome",
    ".config/chromium",
)


class PathRefused(Exception):
    """A path that the policy does not allow; the API maps it to HTTP 403."""


class LimitExceeded(Exception):
    """A size, count or depth limit; the API maps it to HTTP 413."""


@dataclass
class PathPolicy:
    roots: list[Path]
    denied: list[Path] = field(default_factory=list)

    @classmethod
    def from_env(cls, config: Config) -> PathPolicy:
        home = Path.home()
        raw = os.environ.get("AGENT_DASHBOARD_FS_ROOTS")
        roots = [Path(p).expanduser() for p in raw.split(os.pathsep) if p] if raw else [home]
        denied = [home / p for p in DENIED_IN_HOME]
        denied += [config.state_dir, config.config_dir, _computemcp_config()]
        return cls(roots=[_resolve(r) for r in roots], denied=[_resolve(d) for d in denied])

    def check(self, path: str | Path) -> Path:
        """Resolve ``path`` and return it, or raise ``PathRefused``."""
        raw = str(path)
        if "\x00" in raw:
            raise PathRefused("invalid path")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            raise PathRefused("path must be absolute")
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            raise PathRefused(f"path does not exist: {raw}") from None
        self.check_resolved(resolved)
        return resolved

    def check_resolved(self, resolved: Path) -> None:
        if not any(resolved.is_relative_to(root) for root in self.roots):
            raise PathRefused(f"{resolved} is outside the allowed roots")
        for denied in self.denied:
            if resolved.is_relative_to(denied):
                raise PathRefused(f"{resolved} is in a protected location")

    def allowed(self, path: Path) -> Path | None:
        try:
            return self.check(path)
        except PathRefused:
            return None


def _resolve(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


# --------------------------------------------------------------------------- names

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def safe_name(name: str) -> str:
    """Validate one path component from the browser; raise ``PathRefused`` if unsafe."""
    if name in ("", ".", "..") or "/" in name or "\\" in name or _CONTROL.search(name):
        raise PathRefused(f"unsafe file name: {name!r}")
    if len(name.encode()) > MAX_NAME_BYTES:
        raise PathRefused(f"file name too long: {name[:40]}...")
    return name


def safe_relative(path: str) -> list[str]:
    """Split a browser-supplied relative path (``folder/sub/file.txt``) into safe parts."""
    if path.startswith("/") or path.startswith("\\"):
        raise PathRefused(f"absolute path in upload: {path!r}")
    parts = [p for p in path.replace("\\", "/").split("/") if p != ""]
    if not parts:
        raise PathRefused("empty file name")
    if len(parts) > MAX_DEPTH:
        raise PathRefused(f"path nested deeper than {MAX_DEPTH} levels")
    return [safe_name(p) for p in parts]


# --------------------------------------------------------------------------- snapshot copy


@dataclass
class SnapshotReport:
    files: int = 0
    bytes: int = 0
    skipped: list[str] = field(default_factory=list)


def snapshot_tree(
    source: Path,
    dest: Path,
    max_bytes: int = COPY_MAX_BYTES,
    max_files: int = COPY_MAX_FILES,
) -> SnapshotReport:
    """Copy ``source`` (resolved, a file or directory) to ``dest`` without following symlinks.

    Files are written without execute bits. Raises ``PathRefused`` for a symlink leaving the
    tree and ``LimitExceeded`` when a limit is passed; ``dest`` is left for the caller to clean.
    """
    report = SnapshotReport()
    root = source

    def count(size: int) -> None:
        report.files += 1
        report.bytes += size
        if report.files > max_files:
            raise LimitExceeded(f"more than {max_files} files")
        if report.bytes > max_bytes:
            raise LimitExceeded(f"more than {max_bytes // MiB} MiB")

    def copy_file(src: Path, dst: Path) -> None:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                report.skipped.append(str(src.relative_to(root.parent)))
                return
            count(info.st_size)
            out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            try:
                copied = 0
                while chunk := os.read(fd, MiB):
                    copied += len(chunk)
                    if copied > info.st_size + MiB:  # the file grew while copying
                        raise LimitExceeded(f"{src} grew while it was copied")
                    os.write(out, chunk)
            finally:
                os.close(out)
            os.utime(dst, ns=(info.st_atime_ns, info.st_mtime_ns))
        finally:
            os.close(fd)

    def visit(src: Path, dst: Path, depth: int) -> None:
        if depth > MAX_DEPTH * 2:
            raise LimitExceeded("directory tree too deep")
        info = os.lstat(src)
        if stat.S_ISLNK(info.st_mode):
            try:
                target = src.resolve(strict=True)
            except (OSError, RuntimeError):
                raise PathRefused(f"broken or looping symlink: {src}") from None
            if not target.is_relative_to(root):
                raise PathRefused(f"symlink leaves the copied folder: {src} -> {target}")
            if target.is_file():
                copy_file(target, dst)
            else:
                report.skipped.append(str(src.relative_to(root.parent)))
            return
        if stat.S_ISDIR(info.st_mode):
            dst.mkdir(mode=0o755)
            with os.scandir(src) as entries:
                names = sorted(e.name for e in entries)
            for name in names:
                visit(src / name, dst / name, depth + 1)
            return
        if stat.S_ISREG(info.st_mode):
            copy_file(src, dst)
            return
        report.skipped.append(str(src.relative_to(root.parent)))

    dest.parent.mkdir(parents=True, exist_ok=True)
    visit(source, dest, 0)
    return report


def _computemcp_config() -> Path:
    """The computeMCP gateway's configuration (its operator token and client tokens)."""
    from agent_dashboard.bridge.gateway import config_dir

    return config_dir()
