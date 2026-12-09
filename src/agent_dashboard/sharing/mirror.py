"""Hard-linked mirrors of host paths inside a shared folder (PLAN.md 11.7).

A mirror entry that is a hard link *is* the user's file: the same inode, under a second name.
Everything here is therefore written so that no operation can change a source:

* Sources are opened component by component from ``/`` with ``O_NOFOLLOW`` (``open_source``),
  so a path checked by the path policy and then swapped for a symlink is refused instead of
  followed. The walk below the source works on directory file descriptors with ``O_NOFOLLOW``
  as well; symlinks inside the tree are never followed (a relative one that stays inside the
  tree is recreated as a symlink, any other is skipped).
* A source file is hard-linked through ``/proc/self/fd/<fd>`` of the ``O_PATH`` descriptor that
  was checked, so the link is made to exactly the inode that was inspected, and the result is
  verified (same device and inode) before it counts.
* Source files are only ever opened read-only (for the copy fallback). Nothing here opens a
  mirror entry for writing, truncates, chmods, chowns or renames anything that may be a link
  to a source: new trees are built under a fresh temporary name and swapped in by renaming the
  host's own *directory entries*; old trees are removed by unlinking names (``rmtree`` with a
  directory fd, which never follows symlinks). Unlinking a name leaves the inode's content and
  mode untouched (only its link count and ctime change).
* Hard links are made only to regular files owned by the dashboard's user on the same
  filesystem. Anything else (another filesystem, a file owned by someone else, a refused link
  under ``fs.protected_hardlinks``) is copied, and the report says how much.
* Special files (FIFOs, sockets, devices) are never opened; they are skipped and listed.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

MiB = 1024 * 1024
GiB = 1024 * MiB

# Limits per mirror (one shared path in one shared folder).
MAX_ENTRIES = 100_000  # files, directories and symlinks together
MAX_COPY_BYTES = 2 * GiB  # bytes the copy fallback may write (hard links cost nothing)
MAX_DEPTH = 64
MAX_SKIPPED_LISTED = 50

_O_PATH = getattr(os, "O_PATH", 0o10000000)
PATH_FLAGS = _O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_TEMP = re.compile(r"^\..+\.(new|old)-[0-9a-f]{8}$")


class MirrorError(Exception):
    """The mirror could not be built (the source changed, a limit, an I/O error)."""


class SourceChanged(MirrorError):
    """A source component turned into a symlink (or vanished) after the policy check."""


@dataclass
class MirrorReport:
    entries: int = 0
    files: int = 0
    linked: int = 0
    copied: int = 0
    bytes: int = 0
    copied_bytes: int = 0
    symlinks: int = 0
    skipped: list[str] = field(default_factory=list)
    # Why files were copied instead of linked ("another filesystem", ...).
    copy_reasons: list[str] = field(default_factory=list)
    is_dir: bool = False

    @property
    def method(self) -> str:
        if self.copied and self.linked:
            return "mixed"
        if self.copied:
            return "copy"
        return "hardlink"

    def skip(self, rel: str, why: str) -> None:
        if len(self.skipped) < MAX_SKIPPED_LISTED:
            self.skipped.append(f"{rel} ({why})")

    def reason(self, why: str) -> None:
        if why not in self.copy_reasons:
            self.copy_reasons.append(why)


@dataclass
class _Ctx:
    report: MirrorReport
    allow_link: bool
    dst_dev: int
    uid: int
    max_entries: int
    max_copy_bytes: int


# --------------------------------------------------------------------------- sources


@contextmanager
def open_source(resolved: Path) -> Iterator[int]:
    """Yield an ``O_PATH`` fd of ``resolved`` (absolute, no symlinks in it), opened component
    by component without following any symlink. Raises ``SourceChanged`` when a component is
    a symlink or missing now (it was swapped after the policy resolved it)."""
    if not resolved.is_absolute():
        raise MirrorError("source must be absolute")
    parts = [p for p in resolved.parts[1:]]
    fds: list[int] = [os.open("/", DIR_FLAGS)]
    try:
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            try:
                fd = os.open(part, PATH_FLAGS if last else DIR_FLAGS, dir_fd=fds[-1])
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                    raise SourceChanged(f"{resolved} changed while it was checked") from None
                raise
            fds.append(fd)
        info = os.fstat(fds[-1])
        if stat.S_ISLNK(info.st_mode):
            raise SourceChanged(f"{resolved} is a symlink now")
        yield fds[-1]
    finally:
        for fd in reversed(fds):
            os.close(fd)


def fd_path(fd: int) -> Path:
    """The path the kernel has for an open fd (to re-check it against the path policy)."""
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


# --------------------------------------------------------------------------- building


def _safe_inner_link(target: str, rel_parts: list[str]) -> bool:
    """True for a relative symlink target that stays inside the mirrored tree."""
    if not target or target.startswith("/") or "\x00" in target:
        return False
    depth = len(rel_parts) - 1  # directories between the tree root and the link
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            depth -= 1
            if depth < 0:
                return False
        else:
            depth += 1
    return True


def _count(ctx: _Ctx) -> None:
    ctx.report.entries += 1
    if ctx.report.entries > ctx.max_entries:
        raise MirrorError(
            f"more than {ctx.max_entries} files and folders; use a mount for trees this large"
        )


def _copy_file(pfd: int, info: os.stat_result, dst_fd: int, name: str, ctx: _Ctx) -> None:
    """Copy the regular file behind the ``O_PATH`` fd (read-only) to a new entry ``name``."""
    if ctx.report.copied_bytes + info.st_size > ctx.max_copy_bytes:
        raise MirrorError(
            f"copying would exceed {ctx.max_copy_bytes // MiB} MiB; use a mount for this path"
        )
    # /proc/self/fd/N names exactly the inode inspected; O_NONBLOCK in case it is not a file.
    src = os.open(f"/proc/self/fd/{pfd}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        now = os.fstat(src)
        if (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino) or not stat.S_ISREG(now.st_mode):
            raise SourceChanged(f"{name} changed while it was copied")
        perms = stat.S_IMODE(info.st_mode) & 0o755 | 0o400
        dst = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            perms,
            dir_fd=dst_fd,
        )
        copied = 0
        try:
            while chunk := os.read(src, MiB):
                copied += len(chunk)
                if copied > info.st_size + MiB:
                    raise MirrorError(f"{name} grew while it was copied")
                os.write(dst, chunk)
        finally:
            os.close(dst)
        os.utime(
            name,
            ns=(info.st_atime_ns, info.st_mtime_ns),
            dir_fd=dst_fd,
            follow_symlinks=False,
        )
    finally:
        os.close(src)
    ctx.report.copied += 1
    ctx.report.copied_bytes += copied


def _reuse_copy(
    old_fd: int | None, old_name: str, info: os.stat_result, dst_fd: int, name: str, ctx: _Ctx
) -> bool:
    """Link an unchanged copy from the previous mirror instead of copying again. Only entries
    that are the mirror's own copies qualify (one name only, not the source's inode)."""
    if old_fd is None:
        return False
    try:
        old = os.stat(old_name, dir_fd=old_fd, follow_symlinks=False)
    except OSError:
        return False
    if (
        not stat.S_ISREG(old.st_mode)
        or old.st_nlink != 1
        or old.st_uid != ctx.uid
        or (old.st_dev, old.st_ino) == (info.st_dev, info.st_ino)
        or old.st_size != info.st_size
        or old.st_mtime_ns != info.st_mtime_ns
    ):
        return False
    try:
        os.link(old_name, name, src_dir_fd=old_fd, dst_dir_fd=dst_fd, follow_symlinks=False)
    except OSError:
        return False
    ctx.report.copied += 1
    return True


def _place_file(
    pfd: int,
    info: os.stat_result,
    dst_fd: int,
    name: str,
    old_fd: int | None,
    ctx: _Ctx,
    old_name: str | None = None,
) -> None:
    report = ctx.report
    report.files += 1
    report.bytes += info.st_size
    if ctx.allow_link:
        why = None
        if info.st_dev != ctx.dst_dev:
            why = "another filesystem"
        elif info.st_uid != ctx.uid:
            why = "files you do not own"
        else:
            try:
                os.link(f"/proc/self/fd/{pfd}", name, dst_dir_fd=dst_fd, follow_symlinks=True)
            except OSError as exc:
                if exc.errno == errno.EXDEV:
                    why = "another filesystem"
                elif exc.errno in (errno.EPERM, errno.EACCES):
                    why = "hard link refused by the system"
                elif exc.errno == errno.EMLINK:
                    why = "too many hard links"
                else:
                    raise
            else:
                made = os.stat(name, dir_fd=dst_fd, follow_symlinks=False)
                if (made.st_dev, made.st_ino) == (info.st_dev, info.st_ino):
                    report.linked += 1
                    return
                os.unlink(name, dir_fd=dst_fd)  # our own new name; never the source's
                raise SourceChanged(f"{name} changed while it was linked")
        report.reason(why)
    if _reuse_copy(old_fd, old_name or name, info, dst_fd, name, ctx):
        return
    _copy_file(pfd, info, dst_fd, name, ctx)


def _walk(
    src_fd: int, dst_fd: int, old_fd: int | None, rel: list[str], depth: int, ctx: _Ctx
) -> None:
    if depth > MAX_DEPTH:
        raise MirrorError(f"folders nested deeper than {MAX_DEPTH} levels")
    for name in sorted(os.listdir(src_fd)):
        _count(ctx)
        here = [*rel, name]
        shown = "/".join(here)
        try:
            pfd = os.open(name, PATH_FLAGS, dir_fd=src_fd)
        except FileNotFoundError:
            continue  # removed while walking; the next refresh sees the new state
        try:
            info = os.fstat(pfd)
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                sub = os.open(name, DIR_FLAGS, dir_fd=src_fd)
                try:
                    again = os.fstat(sub)
                    if (again.st_dev, again.st_ino) != (info.st_dev, info.st_ino):
                        raise SourceChanged(f"{shown} changed while it was mirrored")
                    os.mkdir(name, 0o755, dir_fd=dst_fd)
                    new = os.open(name, DIR_FLAGS, dir_fd=dst_fd)
                    old_sub = _open_old(old_fd, name)
                    try:
                        _walk(sub, new, old_sub, here, depth + 1, ctx)
                    finally:
                        os.close(new)
                        if old_sub is not None:
                            os.close(old_sub)
                finally:
                    os.close(sub)
            elif stat.S_ISREG(mode):
                _place_file(pfd, info, dst_fd, name, old_fd, ctx)
            elif stat.S_ISLNK(mode):
                target = os.readlink(name, dir_fd=src_fd)
                if _safe_inner_link(target, here):
                    os.symlink(target, name, dir_fd=dst_fd)
                    ctx.report.symlinks += 1
                else:
                    ctx.report.skip(shown, "symlink leaving the folder")
            else:
                ctx.report.skip(shown, "special file")
        finally:
            os.close(pfd)


def _open_old(old_fd: int | None, name: str) -> int | None:
    if old_fd is None:
        return None
    try:
        return os.open(name, DIR_FLAGS, dir_fd=old_fd)
    except OSError:
        return None


def build(
    source_fd: int,
    parent_fd: int,
    name: str,
    *,
    allow_link: bool = True,
    old_name: str | None = None,
    max_entries: int = MAX_ENTRIES,
    max_copy_bytes: int = MAX_COPY_BYTES,
) -> MirrorReport:
    """Create ``name`` below ``parent_fd`` (it must not exist) as a mirror of the ``O_PATH``
    fd ``source_fd``. ``old_name`` is the previous mirror in the same parent, whose own copies
    are reused when unchanged. On failure the partial entry is removed and the error raised."""
    report = MirrorReport()
    ctx = _Ctx(
        report=report,
        allow_link=allow_link,
        dst_dev=os.fstat(parent_fd).st_dev,
        uid=os.geteuid(),
        max_entries=max_entries,
        max_copy_bytes=max_copy_bytes,
    )
    info = os.fstat(source_fd)
    try:
        if stat.S_ISDIR(info.st_mode):
            report.is_dir = True
            src = os.open(f"/proc/self/fd/{source_fd}", DIR_FLAGS & ~os.O_NOFOLLOW)
            try:
                again = os.fstat(src)
                if (again.st_dev, again.st_ino) != (info.st_dev, info.st_ino):
                    raise SourceChanged("the source changed while it was mirrored")
                os.mkdir(name, 0o755, dir_fd=parent_fd)
                dst = os.open(name, DIR_FLAGS, dir_fd=parent_fd)
                old = _open_old(parent_fd, old_name) if old_name else None
                try:
                    _walk(src, dst, old, [], 0, ctx)
                finally:
                    os.close(dst)
                    if old is not None:
                        os.close(old)
            finally:
                os.close(src)
        elif stat.S_ISREG(info.st_mode):
            _count(ctx)
            old_fd = parent_fd if old_name else None
            _place_file(source_fd, info, parent_fd, name, old_fd, ctx, old_name)
        else:
            raise MirrorError("only files and folders can be shared")
    except BaseException:
        remove_entry(parent_fd, name)
        raise
    return report


# --------------------------------------------------------------------------- placing


def remove_entry(parent_fd: int, name: str) -> bool:
    """Remove the entry ``name`` below ``parent_fd`` by unlinking names only: a directory with
    ``rmtree(dir_fd=)`` (never follows symlinks, never opens a file), else ``unlink``."""
    try:
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(name, dir_fd=parent_fd)
    else:
        os.unlink(name, dir_fd=parent_fd)
    return True


def temp_name(name: str, kind: str) -> str:
    return f".{name[:200]}.{kind}-{secrets.token_hex(4)}"


def is_temp(name: str) -> bool:
    return bool(_TEMP.match(name))


def replace(
    source_fd: int,
    parent_fd: int,
    name: str,
    *,
    allow_link: bool = True,
    max_entries: int = MAX_ENTRIES,
    max_copy_bytes: int = MAX_COPY_BYTES,
) -> MirrorReport:
    """Build a new mirror beside the current one and swap it in. Agents see either the old or
    the new tree, apart from a moment between two renames when a directory is replaced."""
    new = temp_name(name, "new")
    exists = _exists(parent_fd, name)
    report = build(
        source_fd,
        parent_fd,
        new,
        allow_link=allow_link,
        old_name=name if exists else None,
        max_entries=max_entries,
        max_copy_bytes=max_copy_bytes,
    )
    try:
        if exists:
            old = temp_name(name, "old")
            os.rename(name, old, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            os.rename(new, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            remove_entry(parent_fd, old)
        else:
            os.rename(new, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    except BaseException:
        remove_entry(parent_fd, new)
        raise
    return report


def _exists(parent_fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def sweep_temp(root: Path) -> list[str]:
    """Remove half-built and half-removed mirrors (``.<name>.new-*``, ``.<name>.old-*``) left
    by a crash anywhere below ``root``. Only unlinks names."""
    removed: list[str] = []
    if not root.is_dir() or root.is_symlink():
        return removed

    def visit(fd: int, rel: str, depth: int) -> None:
        if depth > 4:  # links/<level>/<id>/<entry>: temp entries are never deeper
            return
        for entry in sorted(os.listdir(fd)):
            info = os.stat(entry, dir_fd=fd, follow_symlinks=False)
            if is_temp(entry):
                remove_entry(fd, entry)
                removed.append(f"{rel}{entry}")
            elif stat.S_ISDIR(info.st_mode) and not entry.startswith("."):
                sub = os.open(entry, DIR_FLAGS, dir_fd=fd)
                try:
                    if depth < 2:  # only walk the level/target directories, not mirrors
                        visit(sub, f"{rel}{entry}/", depth + 1)
                finally:
                    os.close(sub)

    fd = os.open(root, DIR_FLAGS)
    try:
        visit(fd, "", 0)
    finally:
        os.close(fd)
    return removed


# --------------------------------------------------------------------------- watching


def signature(resolved: Path, limit: int = MAX_ENTRIES) -> tuple[int, int]:
    """A cheap fingerprint of the tree (names, types, inodes, sizes, mtimes) without following
    symlinks, and the number of entries seen. Changes when anything is added, removed, renamed,
    replaced or written."""
    acc = 0
    count = 0
    try:
        info = os.lstat(resolved)
    except OSError:
        return (0, -1)
    acc = hash((info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns))
    if not stat.S_ISDIR(info.st_mode):
        return (acc, 1)
    stack = [resolved]
    while stack and count <= limit:
        directory = stack.pop()
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    count += 1
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    acc ^= hash((entry.path, st.st_mode, st.st_ino, st.st_size, st.st_mtime_ns))
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(Path(entry.path))
        except OSError:
            continue
    return (acc, count)
