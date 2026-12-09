"""File operations inside directories an agent can write (PLAN.md 7.1, host visibility rule).

Every directory an agent can write (its mailbox, its agent config, its workspace) may contain
symlinks the agent planted, and a symlink is resolved by whoever follows it. The host therefore
never follows a path below such a directory by name: it opens the directory it trusts (a path
the host created and the agent cannot replace, such as the mailbox's parent) and walks every
further component relative to a directory file descriptor with ``O_NOFOLLOW``. Files are
written to a fresh ``O_EXCL`` temporary name and renamed into place, so a planted symlink is
replaced, never written through; removal uses ``shutil.rmtree(dir_fd=...)``, which does not
follow symlinks.

``trusted`` arguments name directories the host owns (their own path components are followed
as usual); ``parts`` are the components below them, each checked.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import shutil
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_SAFE_PART = re.compile(r"^[^/\x00]{1,255}$")


class UnsafePath(OSError):
    """A component below a trusted directory is not what the host expects (symlink, file)."""


def check_part(name: str) -> str:
    if not _SAFE_PART.match(name) or name in (".", ".."):
        raise UnsafePath(errno.EINVAL, f"invalid path component {name!r}")
    return name


def open_dir_at(dir_fd: int | None, name: str) -> int:
    """Open ``name`` (relative to ``dir_fd``) as a directory without following a symlink."""
    try:
        return os.open(name, DIR_FLAGS, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafePath(exc.errno, f"{name} is not a directory (symlink or file)") from None
        raise


def ensure_dir_at(dir_fd: int, name: str, mode: int = 0o755) -> int:
    """Open ``name`` below ``dir_fd`` as a real directory, creating it if missing."""
    check_part(name)
    try:
        return open_dir_at(dir_fd, name)
    except FileNotFoundError:
        pass
    try:
        os.mkdir(name, mode, dir_fd=dir_fd)
    except FileExistsError:
        pass
    return open_dir_at(dir_fd, name)


@contextmanager
def dir_fd(trusted: Path, parts: Sequence[str] = (), create: bool = False) -> Iterator[int]:
    """Yield an fd of ``trusted/parts...``, every part opened without following symlinks."""
    if create:
        trusted.mkdir(parents=True, exist_ok=True)
    fds = [os.open(str(trusted), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)]
    try:
        for part in parts:
            check_part(part)
            fds.append(ensure_dir_at(fds[-1], part) if create else open_dir_at(fds[-1], part))
        yield fds[-1]
    finally:
        for fd in reversed(fds):
            os.close(fd)


def write_at(dir_fd: int, name: str, data: bytes, mode: int = 0o644) -> None:
    """Write ``name`` below ``dir_fd`` atomically; a symlink at ``name`` is replaced."""
    check_part(name)
    tmp = f".{name[:200]}.{secrets.token_hex(4)}.tmp"
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        mode,
        dir_fd=dir_fd,
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except OSError:
            pass
        raise


def write_file(trusted: Path, parts: Sequence[str], data: bytes, mode: int = 0o644) -> None:
    """Write ``trusted/parts...`` (directories created as needed, none followed)."""
    *dirs, name = parts
    with dir_fd(trusted, dirs, create=True) as fd:
        write_at(fd, name, data, mode)


def read_file(trusted: Path, parts: Sequence[str], limit: int) -> bytes | None:
    """Read a regular file below ``trusted`` without following symlinks; None when missing.

    Raises ``UnsafePath`` for a symlink or non-regular file, ``OSError`` above ``limit``.
    """
    *dirs, name = parts
    try:
        with dir_fd(trusted, dirs) as parent:
            try:
                fd = os.open(
                    check_part(name),
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                    dir_fd=parent,
                )
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise UnsafePath(exc.errno, f"{name} is a symlink") from None
                raise
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise UnsafePath(errno.EINVAL, f"{name} is not a regular file")
        chunks, total = [], 0
        while chunk := os.read(fd, 65536):
            total += len(chunk)
            if total > limit:
                raise OSError(errno.EFBIG, f"{name} is larger than {limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def remove_at(dir_fd: int, name: str) -> bool:
    """Remove ``name`` below ``dir_fd`` (a whole tree for a directory), never following links."""
    check_part(name)
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)
    return True


def remove(trusted: Path, parts: Sequence[str]) -> bool:
    *dirs, name = parts
    try:
        with dir_fd(trusted, dirs) as fd:
            return remove_at(fd, name)
    except FileNotFoundError:
        return False


def exists_at(dir_fd: int, name: str) -> bool:
    try:
        os.stat(check_part(name), dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def copy_tree_into(source: Path, dir_fd: int, name: str) -> None:
    """Copy the host-owned ``source`` (file or tree) to a new entry ``name`` below ``dir_fd``.

    ``source`` is a staged, already validated copy; only regular files and directories are
    copied (symlinks and special files in it are skipped), without set-id bits. The target is
    created with ``O_EXCL``/``mkdir``, so nothing that already exists there is written through.
    """
    check_part(name)
    info = os.lstat(source)
    if stat.S_ISREG(info.st_mode):
        _copy_file(source, dir_fd, name, info.st_mode)
        return
    if not stat.S_ISDIR(info.st_mode):
        raise UnsafePath(errno.EINVAL, f"{source} is neither a file nor a directory")
    os.mkdir(name, 0o755, dir_fd=dir_fd)
    sub = open_dir_at(dir_fd, name)
    try:
        with os.scandir(source) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False):
                copy_tree_into(Path(entry.path), sub, entry.name)
    finally:
        os.close(sub)


def _copy_file(source: Path, dir_fd: int, name: str, mode: int) -> None:
    perms = 0o755 if mode & 0o111 else 0o644
    src = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        dst = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            perms,
            dir_fd=dir_fd,
        )
        try:
            while chunk := os.read(src, 1 << 20):
                os.write(dst, chunk)
        finally:
            os.close(dst)
    finally:
        os.close(src)


def unique_name(dir_fd: int, name: str) -> str:
    """``name``, or ``stem-2.suffix``, ``stem-3.suffix``, ... whichever is free below ``dir_fd``."""
    check_part(name)
    if not exists_at(dir_fd, name):
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    for n in range(2, 1000):
        candidate = f"{stem}-{n}{suffix}"
        if not exists_at(dir_fd, candidate):
            return candidate
    raise FileExistsError(f"no free name for {name}")
