"""The promise of PLAN.md 11.7 "a mirror can't change files in your home": no mirror
operation writes to, truncates, chmods, chowns, renames or deletes a source file or directory.

Each test snapshots the source tree (and a directory outside it that symlinks point to), runs
mirror operations under ``SourceGuard`` (which refuses and records any changing call aimed at a
source inode or a name in a source directory), and compares the snapshot afterwards.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from agent_dashboard import safefs
from agent_dashboard.sharing import mirror

from .conftest import link_counts, snapshot


def build_into(src: Path, dest_parent: Path, name: str = "m", **kw) -> mirror.MirrorReport:
    dest_parent.mkdir(parents=True, exist_ok=True)
    with mirror.open_source(src.resolve()) as fd, safefs.dir_fd(dest_parent) as parent:
        return mirror.replace(fd, parent, name, **kw)


def remove_from(dest_parent: Path, name: str = "m") -> None:
    with safefs.dir_fd(dest_parent) as parent:
        mirror.remove_entry(parent, name)


def test_build_refresh_remove_leave_sources_identical(sources, tmp_path, guarded):
    src, outside = sources
    before = snapshot(src, outside)
    counts = link_counts(src)
    dest = tmp_path / "shared" / "links" / "project"
    with guarded(src, outside):
        report = build_into(src, dest)
        build_into(src, dest)  # refresh: a new tree swapped in, the old one unlinked
        m = dest / "m"
        assert (m / "a.txt").read_text() == "alpha\n"
        assert os.stat(m / "a.txt").st_ino == os.stat(src / "a.txt").st_ino  # a hard link
        assert report.linked >= 6 and report.copied == 0
        remove_from(dest)
    assert not (dest / "m").exists()
    assert snapshot(src, outside) == before  # byte for byte, mode for mode, same inodes
    assert link_counts(src) == counts  # no name of ours is left on a source inode


def test_mirror_never_follows_symlinks_out_of_the_tree(sources, tmp_path, guarded):
    src, outside = sources
    dest = tmp_path / "shared"
    with guarded(src, outside):
        report = build_into(src, dest)
    m = dest / "m"
    # Links that stay inside are recreated as the same relative symlinks.
    assert os.readlink(m / "docs" / "to-b") == "b.md"
    assert os.readlink(m / "up-to-a") == "docs/../a.txt"
    # Links that leave (absolute, relative with .., to a directory) are skipped and listed.
    for name in ("abs-out", "docs/rel-out", "dir-out"):
        assert not os.path.lexists(m / name)
        assert any(s.startswith(name) for s in report.skipped)
    # Nothing outside reached the mirror, not even as a hard link.
    secret = outside / "secret.txt"
    assert os.stat(secret).st_nlink == 1
    for path in m.rglob("*"):
        if not path.is_symlink():
            assert path.read_bytes() != secret.read_bytes() if path.is_file() else True
    # A dangling inner link is kept as it is (it points nowhere, on the host and in a task).
    assert os.readlink(m / "dangling") == "nowhere"


@pytest.mark.parametrize(
    ("patch", "reason"),
    [(errno.EPERM, "hard link refused by the system")],  # fs.protected_hardlinks
)
def test_copy_fallback(sources, tmp_path, monkeypatch, guarded, patch, reason):
    src, outside = sources
    before = snapshot(src, outside)
    if patch == "geteuid":
        uid = os.geteuid()
        monkeypatch.setattr(mirror.os, "geteuid", lambda: uid + 1)
    else:
        real_link = os.link

        def refuse(src_, dst, *args, **kw):
            if str(src_).startswith("/proc/self/fd/"):
                raise OSError(patch, os.strerror(patch))
            return real_link(src_, dst, *args, **kw)

        monkeypatch.setattr(mirror.os, "link", refuse)
    dest = tmp_path / "shared"
    with guarded(src, outside):
        report = build_into(src, dest)
        build_into(src, dest)  # a refresh reuses the unchanged copies instead of copying
    m = dest / "m"
    assert report.linked == 0 and report.copied == report.files
    assert report.copy_reasons == [reason]
    assert report.copied_bytes == sum(
        p.stat().st_size for p in src.rglob("*") if p.is_file() and not p.is_symlink()
    )
    assert (m / "docs" / "deep" / "c.bin").read_bytes() == (src / "docs/deep/c.bin").read_bytes()
    assert os.stat(m / "a.txt").st_ino != os.stat(src / "a.txt").st_ino
    # Copies keep the owner's restrictions and never gain write or set-id bits for others.
    assert stat.S_IMODE(os.stat(m / "private.key").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(m / "run.sh").st_mode) == 0o750
    with guarded(src, outside):
        remove_from(dest)
    assert snapshot(src, outside) == before


def test_single_file_source(sources, tmp_path, guarded):
    src, outside = sources
    before = snapshot(src, outside)
    dest = tmp_path / "shared"
    with guarded(src, outside):
        report = build_into(src / "docs" / "b.md", dest, name="b.md")
        build_into(src / "docs" / "b.md", dest, name="b.md")
        assert os.stat(dest / "b.md").st_ino == os.stat(src / "docs" / "b.md").st_ino
        remove_from(dest, "b.md")
    assert report.files == 1 and report.linked == 1
    assert snapshot(src, outside) == before


def test_guard_catches_a_write(sources, tmp_path, monkeypatch):
    """The guard itself works: writing or chmodding through a hard link is caught."""
    from .conftest import SourceGuard

    src, outside = sources
    dest = tmp_path / "shared"
    build_into(src, dest)
    guard = SourceGuard([src, outside])
    with monkeypatch.context() as m:
        guard.install(m)
        with pytest.raises(PermissionError):
            os.open(dest / "m" / "a.txt", os.O_WRONLY)
        with pytest.raises(PermissionError):
            os.chmod(dest / "m" / "a.txt", 0o777)
        with pytest.raises(PermissionError):
            os.unlink(src / "a.txt")
    assert len(guard.violations) == 3
