"""The desktop terminal for interactive commands: chosen by setting or found on PATH, and
opened under ``sh`` whatever the user's shell."""

import asyncio
import os
import shutil

import pytest

from agent_dashboard.runtime.terok import terminal
from agent_dashboard.runtime.terok.terminal import (
    TerminalUnavailable,
    open_command_terminal,
    terminal_argv,
)


def install(bin_dir, name, body='exec "$@"'):
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def bin_dir(tmp_path, monkeypatch):
    path = tmp_path / "bin"
    path.mkdir()
    for tool in ("sh", "sleep"):  # only these: no real terminal of the host is found
        os.symlink(shutil.which(tool), path / tool)
    monkeypatch.setenv("PATH", str(path))
    for variable in ("AGENT_DASHBOARD_TERMINAL", "TERMINAL"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    return path


def test_the_first_installed_known_terminal_is_used(bin_dir):
    with pytest.raises(TerminalUnavailable, match="AGENT_DASHBOARD_TERMINAL"):
        terminal_argv("T")
    kitty = install(bin_dir, "kitty")
    assert terminal_argv("T") == ([kitty, "--title", "T"], "kitty")
    gnome = install(bin_dir, "gnome-terminal")
    assert terminal_argv("T") == ([gnome, "--window", "--title", "T", "--"], "gnome-terminal")


def test_a_set_terminal_wins_with_its_own_arguments(bin_dir):
    install(bin_dir, "gnome-terminal")
    konsole = install(bin_dir, "konsole")
    tilix = install(bin_dir, "tilix")
    env = {"TERMINAL": "konsole"}
    assert terminal_argv("T", env) == ([konsole, "-p", "tabtitle=T", "-e"], "konsole")
    env["AGENT_DASHBOARD_TERMINAL"] = "tilix"  # unknown: the common ``-e``
    assert terminal_argv("T", env) == ([tilix, "-e"], "tilix")
    env["AGENT_DASHBOARD_TERMINAL"] = "tilix --new-window -x"  # a prefix, used as given
    assert terminal_argv("T", env) == ([tilix, "--new-window", "-x"], "tilix")
    with pytest.raises(TerminalUnavailable, match="not installed"):
        terminal_argv("T", {"AGENT_DASHBOARD_TERMINAL": "nope"})


def test_the_command_runs_under_sh_in_the_window(bin_dir, tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    monkeypatch.setenv("AGENT_DASHBOARD_TERMINAL", "fake-term -e")
    install(bin_dir, "fake-term", 'shift; exec "$@"')
    asyncio.run(open_command_terminal("T", "failed", "sh", "-c", f"echo ran > {out}"))
    assert out.read_text() == "ran\n"


def test_a_terminal_that_cannot_open_a_window_is_reported(bin_dir):
    install(bin_dir, "xterm", "echo 'cannot open display' >&2; exit 1")
    with pytest.raises(TerminalUnavailable, match="cannot open display"):
        asyncio.run(open_command_terminal("T", "failed", "true"))


def test_a_window_that_stays_open_counts_as_opened(bin_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(terminal, "START_S", 0.2)
    install(bin_dir, "foot", "sleep 1")

    async def run():
        await open_command_terminal("T", "failed", "true")
        assert len(terminal._running) == 1
        await asyncio.gather(*terminal._running)  # the window closes; the terminal is reaped
        assert not terminal._running

    asyncio.run(run())


def test_no_display_no_terminal(bin_dir, monkeypatch):
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(TerminalUnavailable, match="no desktop display"):
        asyncio.run(open_command_terminal("T", "failed", "true"))
