"""Fixtures for the sharing tests: a source tree the test creates, a snapshot of every byte,
mode and owner in it, and a guard that fails the test on any call that would change a source.

Every test builds its sources below its own ``tmp_path``; nothing here touches a real user
directory.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND


def make_tree(root: Path, outside: Path) -> Path:
    """A source tree with files, nesting, modes, a hard link, symlinks inside and out."""
    src = root / "project-data"
    (src / "docs" / "deep").mkdir(parents=True)
    (src / "empty").mkdir()
    (src / "a.txt").write_text("alpha\n")
    (src / "docs" / "b.md").write_text("# beta\n")
    (src / "docs" / "deep" / "c.bin").write_bytes(os.urandom(70_000))
    (src / "run.sh").write_text("#!/bin/sh\necho hi\n")
    (src / "run.sh").chmod(0o750)
    (src / "private.key").write_text("not really secret\n")
    (src / "private.key").chmod(0o600)
    (src / "readonly.txt").write_text("ro\n")
    (src / "readonly.txt").chmod(0o444)
    os.link(src / "a.txt", src / "docs" / "a-again.txt")
    (src / "docs" / "to-b").symlink_to("b.md")  # inside the tree
    (src / "up-to-a").symlink_to("docs/../a.txt")  # inside the tree
    outside.mkdir(parents=True, exist_ok=True)
    (outside / "secret.txt").write_text("outside the shared tree\n")
    (src / "abs-out").symlink_to(outside / "secret.txt")  # absolute, leaves the tree
    (src / "docs" / "rel-out").symlink_to("../../outside/secret.txt")  # relative, leaves
    (src / "dir-out").symlink_to(outside)  # a directory outside
    (src / "dangling").symlink_to("nowhere")
    os.mkfifo(src / "pipe")
    return src


def snapshot(*roots: Path) -> dict[str, tuple]:
    """Everything a mirror operation must not change: per entry its type, permission bits,
    owner, size, mtime, inode and content (files) or target (symlinks). Not ctime or the link
    count, which every hard link and unlink of a name changes by definition."""
    result: dict[str, tuple] = {}
    for root in roots:
        for path in [root, *sorted(root.rglob("*"))]:
            info = os.lstat(path)
            mode = info.st_mode
            extra: object = None
            if stat.S_ISREG(mode):
                extra = hashlib.sha256(path.read_bytes()).hexdigest()
            elif stat.S_ISLNK(mode):
                extra = os.readlink(path)
            result[str(path)] = (
                stat.S_IFMT(mode),
                stat.S_IMODE(mode),
                info.st_uid,
                info.st_gid,
                info.st_size,
                info.st_mtime_ns,
                info.st_ino,
                extra,
            )
    return result


def link_counts(root: Path) -> dict[str, int]:
    return {
        str(p): os.lstat(p).st_nlink
        for p in [root, *root.rglob("*")]
        if stat.S_ISREG(os.lstat(p).st_mode)
    }


class SourceGuard:
    """Wraps the os calls that change files; any of them aimed at a source inode, or at a name
    inside a source directory, is recorded as a violation (and still refused with EPERM)."""

    def __init__(self, roots: list[Path]) -> None:
        self.files: set[tuple[int, int]] = set()
        self.dirs: set[tuple[int, int]] = set()
        for root in roots:
            for path in [root, *root.rglob("*")]:
                info = os.lstat(path)
                key = (info.st_dev, info.st_ino)
                if stat.S_ISDIR(info.st_mode):
                    self.dirs.add(key)
                elif not stat.S_ISLNK(info.st_mode):
                    self.files.add(key)
        self.violations: list[str] = []
        self.calls = 0

    # -- helpers
    def _key(self, info: os.stat_result) -> tuple[int, int]:
        return (info.st_dev, info.st_ino)

    def _target(self, path, dir_fd=None, follow=True):
        try:
            if isinstance(path, int):
                return self._key(os.fstat(path))
            return self._key(os.stat(path, dir_fd=dir_fd, follow_symlinks=follow))
        except OSError:
            return None

    def _parent(self, path, dir_fd=None):
        try:
            if dir_fd is not None and not os.path.isabs(os.fsdecode(path)):
                head = os.path.dirname(os.fsdecode(path))
                if head:
                    return self._key(os.stat(head, dir_fd=dir_fd))
                return self._key(os.fstat(dir_fd))
            return self._key(os.stat(os.path.dirname(os.path.abspath(os.fsdecode(path)))))
        except OSError:
            return None

    def _flag(self, what: str) -> None:
        self.violations.append(what)
        raise PermissionError(errno.EPERM, f"guard: {what}")

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        guard = self
        real = {
            name: getattr(os, name)
            for name in (
                "open",
                "write",
                "chmod",
                "fchmod",
                "chown",
                "lchown",
                "fchown",
                "utime",
                "truncate",
                "ftruncate",
                "unlink",
                "remove",
                "rmdir",
                "rename",
                "replace",
                "mkdir",
                "symlink",
                "link",
            )
        }

        def g_open(path, flags, mode=0o777, *, dir_fd=None):
            guard.calls += 1
            if flags & os.O_CREAT and guard._parent(path, dir_fd) in guard.dirs:
                guard._flag(f"create in a source directory: {path}")
            fd = real["open"](path, flags, mode, dir_fd=dir_fd)
            if flags & WRITE_FLAGS and guard._key(os.fstat(fd)) in guard.files:
                os.close(fd)
                guard._flag(f"open for writing: {path}")
            return fd

        def g_write(fd, data):
            if guard._key(os.fstat(fd)) in guard.files:
                guard._flag(f"write to a source fd {fd}")
            return real["write"](fd, data)

        def inode_call(name):
            def wrapper(path, *args, dir_fd=None, follow_symlinks=True, **kw):
                guard.calls += 1
                key = guard._target(path, dir_fd, follow_symlinks)
                if key in guard.files or key in guard.dirs:
                    guard._flag(f"{name} on a source: {path}")
                extra = {}
                if dir_fd is not None:
                    extra["dir_fd"] = dir_fd
                if not follow_symlinks:
                    extra["follow_symlinks"] = False
                return real[name](path, *args, **extra, **kw)

            return wrapper

        def fd_call(name):
            def wrapper(fd, *args, **kw):
                if guard._key(os.fstat(fd)) in guard.files | guard.dirs:
                    guard._flag(f"{name} on a source fd")
                return real[name](fd, *args, **kw)

            return wrapper

        def name_call(name):
            def wrapper(path, *args, dir_fd=None, **kw):
                guard.calls += 1
                if guard._parent(path, dir_fd) in guard.dirs:
                    guard._flag(f"{name} of a name in a source directory: {path}")
                if dir_fd is not None:
                    kw["dir_fd"] = dir_fd
                return real[name](path, *args, **kw)

            return wrapper

        def two_names(name):
            def wrapper(src, dst, *, src_dir_fd=None, dst_dir_fd=None, **kw):
                guard.calls += 1
                if name != "link" and guard._parent(src, src_dir_fd) in guard.dirs:
                    guard._flag(f"{name} from a source directory: {src}")
                if guard._parent(dst, dst_dir_fd) in guard.dirs:
                    guard._flag(f"{name} into a source directory: {dst}")
                return real[name](src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd, **kw)

            return wrapper

        def g_symlink(src, dst, target_is_directory=False, *, dir_fd=None):
            if guard._parent(dst, dir_fd) in guard.dirs:
                guard._flag(f"symlink into a source directory: {dst}")
            return real["symlink"](src, dst, target_is_directory, dir_fd=dir_fd)

        monkeypatch.setattr(os, "open", g_open)
        monkeypatch.setattr(os, "write", g_write)
        for name in ("chmod", "chown", "lchown", "utime", "truncate"):
            monkeypatch.setattr(os, name, inode_call(name))
        for name in ("fchmod", "fchown", "ftruncate"):
            monkeypatch.setattr(os, name, fd_call(name))
        for name in ("unlink", "remove", "rmdir", "mkdir"):
            monkeypatch.setattr(os, name, name_call(name))
        for name in ("rename", "replace", "link"):
            monkeypatch.setattr(os, name, two_names(name))
        monkeypatch.setattr(os, "symlink", g_symlink)


@pytest.fixture
def sources(tmp_path, monkeypatch):
    """(source tree, outside dir); the path policy allows exactly ``tmp_path/allowed``."""
    allowed = tmp_path / "allowed"
    src = make_tree(allowed, allowed / "outside")
    monkeypatch.setenv("AGENT_DASHBOARD_FS_ROOTS", str(allowed))
    return src, allowed / "outside"


@pytest.fixture
def guarded(monkeypatch):
    """Call with the source roots to install the guard; check ``.violations`` at the end."""
    guards: list[SourceGuard] = []

    @contextmanager
    def install(*roots: Path):
        guard = SourceGuard(list(roots))
        with monkeypatch.context() as m:
            guard.install(m)
            guards.append(guard)
            yield guard
        assert guard.violations == []

    yield install
    for guard in guards:
        assert guard.violations == [], guard.violations
