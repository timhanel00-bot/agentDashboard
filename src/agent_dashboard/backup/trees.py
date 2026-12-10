"""Directory trees as tar streams, for directories an agent can write (PLAN.md 7.1).

Packing never follows a symlink: the links themselves are stored. Unpacking writes into a new
directory first, so a damaged backup leaves the old content alone, and opens every component
with ``O_NOFOLLOW``: a link in the archive is created but never written through.
"""

from __future__ import annotations

import os
import secrets
import stat
import tarfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from agent_dashboard import safefs

Progress = Callable[[int], None]
CHUNK = 1 << 20
TEMP_PREFIX = ".agentdash-restore-"


class BadArchive(Exception):
    """The backup is damaged or holds something a backup never holds."""


class _Exact:
    """Reads exactly ``size`` bytes: a file that shrinks while it is read is padded."""

    def __init__(self, fd: int, size: int, progress: Progress) -> None:
        self.fd, self.left, self.progress = fd, size, progress

    def read(self, count: int = -1) -> bytes:
        count = self.left if count < 0 else min(count, self.left)
        if not count:
            return b""
        data = os.read(self.fd, count) or b"\0" * count
        self.left -= len(data)
        self.progress(len(data))
        return data


def pack(
    trusted: Path, name: str, out: IO[bytes], progress: Progress, skip: frozenset[str] = frozenset()
) -> list[str]:
    """Write the directory ``trusted/name`` to ``out``. ``skip`` names top-level entries.
    Returns what could not be read."""
    unreadable: list[str] = []
    with (
        safefs.dir_fd(trusted, [name]) as root,
        tarfile.open(fileobj=out, mode="w|", format=tarfile.PAX_FORMAT) as tar,
    ):
        walk = os.fwalk(
            ".",
            dir_fd=root,
            follow_symlinks=False,
            onerror=lambda exc: unreadable.append(str(exc.filename)),
        )
        for path, dirs, files, fd in walk:
            rel = path.removeprefix(".").lstrip("/")
            if not rel:
                dirs[:] = [d for d in dirs if d not in skip and not d.startswith(TEMP_PREFIX)]
                files = [f for f in files if f not in skip]
            else:
                info = _info(rel, os.fstat(fd))
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            dirs.sort()
            # ``fwalk`` lists links to directories under ``dirs`` without entering them.
            for entry in [*dirs, *sorted(files)]:
                name = f"{rel}/{entry}".lstrip("/")
                try:
                    _add(tar, fd, entry, name, progress)
                except PermissionError:
                    unreadable.append(name)
    return unreadable


def _info(name: str, st: os.stat_result) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.mode = stat.S_IMODE(st.st_mode) & 0o777
    info.mtime = st.st_mtime
    return info


def _add(tar: tarfile.TarFile, dir_fd: int, entry: str, name: str, progress: Progress) -> None:
    try:
        st = os.stat(entry, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            info = _info(name, st)
            info.type, info.linkname = tarfile.SYMTYPE, os.readlink(entry, dir_fd=dir_fd)
            tar.addfile(info)
            return
        if not stat.S_ISREG(st.st_mode):
            return  # directories are walked; sockets, pipes and devices have no content
        fd = os.open(
            entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd
        )
    except FileNotFoundError:
        return  # deleted by a running agent
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode):
            info = _info(name, st)
            info.size = st.st_size
            tar.addfile(info, _Exact(fd, st.st_size, progress))  # type: ignore[arg-type]
    finally:
        os.close(fd)


def unpack(
    source: IO[bytes],
    trusted: Path,
    name: str,
    progress: Progress,
    keep: frozenset[str] = frozenset(),
) -> None:
    """Make ``trusted/name`` hold exactly what ``source`` does; ``keep`` names top-level entries
    that stay as they are. The directory itself is kept (it may be a mount point). The old
    content is moved aside and deleted only once the new one is in place."""
    with safefs.dir_fd(trusted, [name], create=True) as root:
        temp = TEMP_PREFIX + secrets.token_hex(4)
        os.mkdir(temp, 0o700, dir_fd=root)
        try:
            with _open_dirs(root, [temp, "new"]) as new, _open_dirs(root, [temp, "old"]) as old:
                _extract(source, new, progress)
                _make_writable(root)
                _move(root, old, keep | {temp})
                try:
                    _move(new, root, keep)
                except OSError:
                    _move(root, new, keep | {temp})
                    _move(old, root, keep)
                    raise
        finally:
            safefs.remove_at(root, temp)


def _move(source: int, target: int, keep: frozenset[str]) -> None:
    for entry in os.listdir(source):
        if entry not in keep:
            os.rename(entry, entry, src_dir_fd=source, dst_dir_fd=target)


def _make_writable(root: int) -> None:
    """Read-only folders (Go's module cache has them) can be neither moved nor deleted."""
    for _path, _dirs, _files, fd in os.fwalk(".", dir_fd=root, follow_symlinks=False):
        st = os.fstat(fd)
        if st.st_uid == os.getuid() and st.st_mode & 0o700 != 0o700:
            os.fchmod(fd, stat.S_IMODE(st.st_mode) | 0o700)


def _extract(source: IO[bytes], root: int, progress: Progress) -> None:
    folders: list[tuple[str, tarfile.TarInfo]] = []
    try:
        with tarfile.open(fileobj=source, mode="r|") as tar:
            for info in tar:
                parts = info.name.split("/")
                if any(part in ("", ".", "..") or "\0" in part for part in parts):
                    raise BadArchive(f"unsafe path in the backup: {info.name!r}")
                *dirs, entry = parts
                with _open_dirs(root, dirs) as parent:
                    if info.isdir():
                        os.close(safefs.ensure_dir_at(parent, entry))
                        folders.append((info.name, info))
                    elif info.issym():
                        os.symlink(info.linkname, entry, dir_fd=parent)
                    elif info.isreg():
                        _write(tar, info, parent, entry, progress)
                    else:
                        raise BadArchive(f"unexpected entry in the backup: {info.name!r}")
    except (tarfile.TarError, EOFError, FileExistsError, safefs.UnsafePath) as exc:
        raise BadArchive(f"the backup is damaged: {exc}") from exc
    for path, info in reversed(folders):  # inner first: writing into a folder changes its time
        with _open_dirs(root, path.split("/")) as fd:
            os.fchmod(fd, info.mode & 0o777 | 0o700)
            os.utime(fd, (info.mtime, info.mtime))


@contextmanager
def _open_dirs(root: int, parts: list[str]) -> Iterator[int]:
    fd = os.dup(root)
    try:
        for part in parts:
            child = safefs.ensure_dir_at(fd, part)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _write(
    tar: tarfile.TarFile, info: tarfile.TarInfo, parent: int, entry: str, progress: Progress
) -> None:
    data = tar.extractfile(info)
    assert data is not None
    fd = os.open(
        entry,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
        dir_fd=parent,
    )
    with os.fdopen(fd, "wb") as out:
        while chunk := data.read(CHUNK):
            out.write(chunk)
            progress(len(chunk))
        out.flush()
        os.fchmod(fd, info.mode & 0o777)
        os.utime(fd, (info.mtime, info.mtime))
