"""The helper's workaround for empty credential mount points left by a container."""

import os

from agent_dashboard.runtime.terok import helper


def test_removes_only_empty_files_of_another_owner(tmp_path, monkeypatch):
    (tmp_path / "_opper-config").mkdir()
    (tmp_path / "_claude-config").mkdir()
    empty = tmp_path / "_opper-config" / "config.json"
    empty.write_bytes(b"")
    real = tmp_path / "_claude-config" / ".credentials.json"
    real.write_text("{}")
    paths = ["_opper-config/config.json", "_claude-config/.credentials.json", "_x/missing.json"]

    assert helper.clear_stale_mountpoints(tmp_path, paths) == []  # all ours: untouched
    assert empty.exists()

    monkeypatch.setattr(os, "getuid", lambda: os.stat(empty).st_uid + 1)
    assert helper.clear_stale_mountpoints(tmp_path, paths) == [str(empty)]
    assert not empty.exists()
    assert real.read_text() == "{}"  # content is never removed


def test_symlinks_are_left_alone(tmp_path, monkeypatch):
    (tmp_path / "d").mkdir()
    target = tmp_path / "target"
    target.write_bytes(b"")
    (tmp_path / "d" / "config.json").symlink_to(target)
    monkeypatch.setattr(os, "getuid", lambda: os.stat(target).st_uid + 1)

    assert helper.clear_stale_mountpoints(tmp_path, ["d/config.json"]) == []
    assert (tmp_path / "d" / "config.json").is_symlink()
