"""Host side of the mailbox transport (PLAN.md 4.1).

The mailbox directory belongs to the agent: anything in it may have been planted by a hostile
or confused agent. Every operation here therefore works through directory file descriptors
opened with ``O_NOFOLLOW``, so a symlink in place of ``outbox/``, ``inbox/`` or a file never
redirects a host read or write elsewhere:

* reading: only regular files, opened with ``O_NOFOLLOW | O_NONBLOCK`` relative to the outbox
  fd, size checked with ``fstat`` before reading and capped while reading;
* writing: a fresh ``*.tmp`` created with ``O_CREAT | O_EXCL | O_NOFOLLOW`` and renamed into
  place (a rename replaces a planted symlink instead of following it);
* a subdirectory that is not a real directory is renamed aside and recreated.

Attachments (PLAN.md 11.9): ``anet send --file`` stages the files in
``outbox/files/<entry id>/<name>`` before writing the entry. ``take_files`` copies them out the
same way: every directory opened with ``O_NOFOLLOW`` below the outbox fd, every file opened with
``O_NOFOLLOW | O_NONBLOCK``, checked to be regular with ``fstat`` on the open descriptor, and
read from that descriptor with the size limit enforced while copying (so a file swapped or grown
after the check cannot get past it). Staged folders left without an entry are removed when
stale.

Nothing read from a mailbox is ever executed or interpreted beyond JSON parsing and validation.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import secrets
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_ENTRY_BYTES = 256 * 1024
# Files per outbox scan; the rest waits for the next poll (flood protection).
MAX_ENTRIES_PER_SCAN = 64
# Skills and ``bin/anet`` live in the host-owned shared folder, not here (PLAN.md 7.1).
SUBDIRS = ("inbox", "outbox", "replies")
ENTRY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.json$")
TMP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.tmp$")
# Leftover *.tmp files older than this are treated as junk and rejected.
STALE_TMP_S = 600

# Attachments staged by ``anet`` (``outbox/files/<entry id>/``), see ``take_files``.
FILES_DIR = "files"
MAX_FILES = 20
FILE_NAME = re.compile(r"^[^/\x00\n\r]{1,200}$")

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class MailboxError(Exception):
    pass


class AttachmentProblem(Exception):
    """A staged attachment the host refuses; the message is written for the sending agent."""


def valid_file_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(FILE_NAME.match(name))
        and not name.startswith(".")
        and name.strip() == name
    )


def stamp_name(suffix: str = ".json") -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{secrets.token_hex(6)}{suffix}"


@dataclass
class RawEntry:
    """One outbox file, read but not yet validated."""

    name: str
    data: bytes | None
    # Set when the file was rejected before parsing (symlink, too large, odd name, ...).
    problem: str | None = None


def _open_dir(name: str, dir_fd: int | None = None) -> int:
    return os.open(name, _DIR_FLAGS, dir_fd=dir_fd)


def _ensure_subdir(root_fd: int, name: str, mode: int = 0o755) -> int:
    """Open ``name`` below ``root_fd`` as a real directory, repairing a planted non-directory."""
    try:
        return _open_dir(name, root_fd)
    except FileNotFoundError:
        pass
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise
        # A symlink or a file where a directory belongs: move it aside, never follow it.
        aside = f"{name}.invalid-{secrets.token_hex(4)}"
        log.warning("mailbox: %s is not a directory, moved to %s", name, aside)
        os.rename(name, aside, src_dir_fd=root_fd, dst_dir_fd=root_fd)
    try:
        os.mkdir(name, mode, dir_fd=root_fd)
    except FileExistsError:
        pass
    return _open_dir(name, root_fd)


ENTRY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _too_large(limit: int) -> str:
    return (
        f"the attachments are larger than this channel allows ({limit / 1e6:g} MB per "
        "message); send fewer or smaller files, or put a path the recipient can reach in the text"
    )


def _remove_at(dir_fd: int, name: str) -> None:
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)


def _write_at(dir_fd: int, name: str, data: bytes, mode: int = 0o644) -> None:
    tmp = f".{name}.{secrets.token_hex(4)}.tmp"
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


class Mailbox:
    """One agent's mailbox at a host path that the runtime provides."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    @contextmanager
    def _root_fd(self, create: bool = True) -> Iterator[int]:
        parent, name = self.root.parent, self.root.name
        if create:
            parent.mkdir(parents=True, exist_ok=True)
        parent_fd = _open_dir(str(parent))
        try:
            fd = _ensure_subdir(parent_fd, name) if create else _open_dir(name, parent_fd)
        finally:
            os.close(parent_fd)
        try:
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def _sub_fd(self, *parts: str) -> Iterator[int]:
        with self._root_fd() as fd:
            fds = [fd]
            try:
                for part in parts:
                    fds.append(_ensure_subdir(fds[-1], part))
                yield fds[-1]
            finally:
                for extra in fds[1:]:
                    os.close(extra)

    def ensure(self) -> None:
        with self._root_fd() as fd:
            for sub in SUBDIRS:
                os.close(_ensure_subdir(fd, sub))

    # ------------------------------------------------------------------ host writes

    def write_file(self, subdir: str | None, name: str, data: bytes, mode: int = 0o644) -> None:
        if not (ENTRY_NAME.match(name) or name == "state.json"):
            raise MailboxError(f"refusing to write odd name {name!r}")
        if subdir is None:
            with self._root_fd() as fd:
                _write_at(fd, name, data, mode)
        else:
            with self._sub_fd(*subdir.split("/")) as fd:
                _write_at(fd, name, data, mode)

    def write_json(self, subdir: str | None, name: str, payload: Any) -> None:
        self.write_file(subdir, name, json.dumps(payload, indent=1).encode())

    def deliver(self, payload: dict[str, Any]) -> str:
        """Write one inbox message; returns the file name."""
        name = stamp_name()
        self.write_json("inbox", name, payload)
        return name

    def reply(self, entry_id: str, payload: dict[str, Any]) -> None:
        self.write_json("replies", f"{entry_id}.json", payload)

    # ------------------------------------------------------------------ outbox

    def read_outbox(self, limit: int = MAX_ENTRIES_PER_SCAN) -> list[RawEntry]:
        """Read up to ``limit`` outbox entries and remove them from the outbox.

        Entries that cannot be accepted at file level come back with ``problem`` set and are
        already moved to ``outbox/rejected/``. Valid files are deleted after reading; the
        caller validates the JSON and calls ``reject`` for content problems (the bytes are
        rewritten there by the host).
        """
        if not self.root.is_dir():
            return []
        with self._sub_fd("outbox") as fd:
            return self._scan(fd, limit)

    def _scan(self, fd: int, limit: int) -> list[RawEntry]:
        result: list[RawEntry] = []
        with os.scandir(fd) as it:
            names = sorted(e.name for e in it if e.name not in ("rejected", FILES_DIR))
        now = datetime.now(UTC).timestamp()
        for name in names:
            if len(result) >= limit:
                break
            if name.startswith("."):
                # Hidden names include anet's own in-progress temp files.
                if not name.endswith(".tmp") or self._is_stale(fd, name, now):
                    result.append(self._reject_file(fd, name, "hidden file"))
                continue
            if TMP_NAME.match(name):
                if self._is_stale(fd, name, now):
                    result.append(self._reject_file(fd, name, "stale temporary file"))
                continue
            if not ENTRY_NAME.match(name):
                result.append(self._reject_file(fd, name, "invalid file name"))
                continue
            result.append(self._read_one(fd, name))
        return result

    # ------------------------------------------------------------------ attachments

    def take_files(self, entry_id: str, names: list[str], limit: int, dest: Path) -> list[int]:
        """Copy the staged attachments of ``entry_id`` into the host directory ``dest``
        (created, host-owned) and return their sizes. ``limit`` is the total in bytes.

        Raises ``AttachmentProblem`` with a reason for the agent. The staged folder is removed
        either way (``discard_files``).
        """
        if not ENTRY_ID_RE.match(entry_id):
            raise AttachmentProblem("invalid entry id")
        try:
            if len(names) > MAX_FILES:
                raise AttachmentProblem(f"too many files ({len(names)}, limit {MAX_FILES})")
            for name in names:
                if not valid_file_name(name):
                    raise AttachmentProblem(f"invalid file name {str(name)[:80]!r}")
            if len(set(names)) != len(names):
                raise AttachmentProblem("two attachments have the same name")
            with self._sub_fd("outbox", FILES_DIR) as files_fd:
                try:
                    entry_fd = _open_dir(entry_id, files_fd)
                except FileNotFoundError:
                    raise AttachmentProblem(
                        "the attached files were not found in the outbox (send them with "
                        "`anet send --file`)"
                    ) from None
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise AttachmentProblem(
                            "the attachment folder is a symlink or a file"
                        ) from None
                    raise
                try:
                    return self._copy_files(entry_fd, names, limit, dest)
                finally:
                    os.close(entry_fd)
        finally:
            self.discard_files(entry_id)

    def _copy_files(self, entry_fd: int, names: list[str], limit: int, dest: Path) -> list[int]:
        dest.mkdir(parents=True, exist_ok=True)
        sizes: list[int] = []
        total = 0
        for index, name in enumerate(names):
            try:
                fd = os.open(
                    name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                    dir_fd=entry_fd,
                )
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise AttachmentProblem(
                        f"{name} is a symlink; attach the file itself"
                    ) from None
                if exc.errno == errno.ENOENT:
                    raise AttachmentProblem(f"{name} was not found in the outbox") from None
                raise AttachmentProblem(f"{name} cannot be opened ({exc.strerror})") from None
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise AttachmentProblem(f"{name} is not a regular file")
                if total + info.st_size > limit:
                    raise AttachmentProblem(_too_large(limit))
                out = os.open(
                    dest / str(index),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o644,
                )
                size = 0
                try:
                    while chunk := os.read(fd, 1 << 20):
                        size += len(chunk)
                        if total + size > limit:
                            raise AttachmentProblem(_too_large(limit))
                        os.write(out, chunk)
                finally:
                    os.close(out)
            finally:
                os.close(fd)
            total += size
            sizes.append(size)
        return sizes

    def discard_files(self, entry_id: str) -> None:
        """Remove the staged folder of an entry (never following anything in it)."""
        if not ENTRY_ID_RE.match(entry_id) or not os.path.lexists(self.root / "outbox" / FILES_DIR):
            return
        try:
            with self._sub_fd("outbox", FILES_DIR) as files_fd:
                _remove_at(files_fd, entry_id)
        except OSError as exc:
            log.warning("mailbox: could not remove staged files of %s: %s", entry_id, exc)

    def sweep_files(self, max_age_s: float = STALE_TMP_S) -> int:
        """Remove staged folders older than ``max_age_s`` (their entry never came or was
        rejected). Returns how many were removed."""
        if not (self.root / "outbox" / FILES_DIR).is_dir():
            return 0
        removed = 0
        now = datetime.now(UTC).timestamp()
        with self._sub_fd("outbox", FILES_DIR) as files_fd:
            with os.scandir(files_fd) as it:
                names = [e.name for e in it]
            for name in names:
                try:
                    age = now - os.lstat(name, dir_fd=files_fd).st_mtime
                except OSError:
                    continue
                if age > max_age_s:
                    _remove_at(files_fd, name)
                    removed += 1
        return removed

    def _is_stale(self, fd: int, name: str, now: float) -> bool:
        try:
            return now - os.lstat(name, dir_fd=fd).st_mtime > STALE_TMP_S
        except OSError:
            return False

    def _read_one(self, dir_fd: int, name: str) -> RawEntry:
        try:
            fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd
            )
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                return RawEntry(name, None, "vanished")
            reason = "symlink" if exc.errno == errno.ELOOP else f"cannot open ({exc.strerror})"
            return self._reject_file(dir_fd, name, reason)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                os.close(fd)
                fd = -1
                return self._reject_file(dir_fd, name, "not a regular file")
            if info.st_size > MAX_ENTRY_BYTES:
                os.close(fd)
                fd = -1
                return self._reject_file(dir_fd, name, f"larger than {MAX_ENTRY_BYTES} bytes")
            chunks: list[bytes] = []
            total = 0
            while total <= MAX_ENTRY_BYTES:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if total > MAX_ENTRY_BYTES:
                os.close(fd)
                fd = -1
                return self._reject_file(dir_fd, name, f"larger than {MAX_ENTRY_BYTES} bytes")
        finally:
            if fd >= 0:
                os.close(fd)
        try:
            os.unlink(name, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        return RawEntry(name, b"".join(chunks))

    def _reject_file(self, dir_fd: int, name: str, reason: str) -> RawEntry:
        """Move a file (never followed) to ``outbox/rejected/`` under a safe name."""
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80] or "entry"
        target = f"{stamp_name('')}-{safe.lstrip('.')}.rejected"
        try:
            rejected = _ensure_subdir(dir_fd, "rejected", 0o755)
            try:
                os.rename(name, target, src_dir_fd=dir_fd, dst_dir_fd=rejected)
            finally:
                os.close(rejected)
        except OSError as exc:
            log.warning("mailbox: could not move %r aside (%s); deleting it", name, exc)
            try:
                os.unlink(name, dir_fd=dir_fd)
            except OSError:
                pass
        return RawEntry(name, None, reason)

    def reject_content(self, name: str, data: bytes, reason: str) -> None:
        """Keep a rejected entry's bytes in ``outbox/rejected/`` for the agent to inspect."""
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80]
        try:
            with self._sub_fd("outbox", "rejected") as fd:
                _write_at(fd, f"{stamp_name('')}-{safe}.rejected", data[:MAX_ENTRY_BYTES])
        except OSError as exc:
            log.warning("mailbox: could not keep rejected entry %s: %s", name, exc)
        log.info("mailbox %s: rejected %s: %s", self.root, name, reason)
