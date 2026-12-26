"""The helper's workaround for empty credential mount points left by a container."""

import errno
import os

import pytest

from agent_dashboard.runtime.terok import helper


def test_replaces_only_empty_files_of_another_owner(tmp_path, monkeypatch):
    (tmp_path / "_opper-config").mkdir()
    (tmp_path / "_claude-config").mkdir()
    empty = tmp_path / "_opper-config" / "config.json"
    empty.write_bytes(b"")
    real = tmp_path / "_claude-config" / ".credentials.json"
    real.write_text("{}")
    paths = ["_opper-config/config.json", "_claude-config/.credentials.json", "_x/missing.json"]

    assert helper.replace_stale_mountpoints(tmp_path, paths) == []  # all ours: untouched
    assert empty.exists()

    monkeypatch.setattr(os, "getuid", lambda: os.stat(real).st_uid + 1)
    before = empty.stat().st_ino
    assert helper.replace_stale_mountpoints(tmp_path, paths) == [str(empty)]
    # A new file of ours: a missing one would make the next container leave another.
    after = empty.stat()
    assert (after.st_ino != before, after.st_size, after.st_mode & 0o777) == (True, 0, 0o600)
    assert list(empty.parent.iterdir()) == [empty]
    assert real.read_text() == "{}"  # content is never removed


def test_symlinks_are_left_alone(tmp_path, monkeypatch):
    (tmp_path / "d").mkdir()
    target = tmp_path / "target"
    target.write_bytes(b"")
    (tmp_path / "d" / "config.json").symlink_to(target)
    monkeypatch.setattr(os, "getuid", lambda: os.stat(target).st_uid + 1)

    assert helper.replace_stale_mountpoints(tmp_path, ["d/config.json"]) == []
    assert (tmp_path / "d" / "config.json").is_symlink()


def test_a_start_that_met_another_agents_container_is_tried_again(monkeypatch):
    checks, starts = [], []
    monkeypatch.setattr(helper, "_replace_stale_credential_mountpoints", checks.append)

    def start(failures, code=errno.EPERM):
        starts.append(code)
        if len(starts) <= failures:
            raise PermissionError(code, "not permitted")

    helper._launch("p", lambda: start(2))
    assert (len(starts), checks) == (3, ["p"] * 3)

    starts.clear()
    with pytest.raises(PermissionError):  # it does not try forever
        helper._launch("p", lambda: start(9))
    assert len(starts) == 3

    starts.clear()
    with pytest.raises(PermissionError):  # another cause: said at once
        helper._launch("p", lambda: start(9, errno.EACCES))
    assert len(starts) == 1
