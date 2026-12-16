"""TerokCli subprocess plumbing, with stand-in helper scripts instead of terok."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent_dashboard.runtime.terok import cli
from agent_dashboard.runtime.terok.cli import (
    HELPER,
    TerokCli,
    TerokError,
    explain,
    find_terok_python,
    terok_problem,
)


def script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "helper.py"
    path.write_text("import sys, json, os\n" + body)
    return path


async def test_call_returns_result_and_streams_progress(tmp_path):
    helper = script(
        tmp_path,
        "print('building', file=sys.stderr, flush=True)\n"
        "os.system('echo child-noise 1>&2')\n"
        "print(json.dumps({'ok': True, 'result': {'args': sys.argv[1:]}}))\n",
    )
    lines: list[str] = []
    cli = TerokCli(Path(sys.executable), helper=helper)
    result = await cli.call("new", "proj", "name", progress=lines.append)
    assert result == {"args": ["new", "proj", "name"]}
    assert lines == ["building", "child-noise"]


async def test_call_raises_terok_error(tmp_path):
    cli = TerokCli(
        Path(sys.executable),
        helper=script(tmp_path, "print(json.dumps({'ok': False, 'error': 'Vault locked'}))"),
    )
    with pytest.raises(TerokError, match="Vault locked"):
        await cli.call("start", "p", "t")


async def test_call_without_json_reports_stderr_tail(tmp_path):
    cli = TerokCli(
        Path(sys.executable),
        helper=script(tmp_path, "print('Traceback: boom', file=sys.stderr); sys.exit(3)"),
    )
    with pytest.raises(TerokError, match="boom"):
        await cli.call("status", "p", "t")


async def test_call_timeout(tmp_path):
    cli = TerokCli(
        Path(sys.executable), helper=script(tmp_path, "import time; time.sleep(5)"), timeout=0.3
    )
    with pytest.raises(TerokError, match="timed out"):
        await cli.call("start", "p", "t")


async def test_real_helper_keeps_stdout_clean():
    """The real helper (without terok) answers in one JSON line even for unknown commands."""
    cli = TerokCli(Path(sys.executable))
    assert cli.helper == HELPER
    with pytest.raises(TerokError, match="unknown command"):
        await cli.call("no-such-command")


def test_find_terok_python(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.install, "terok_home", lambda: tmp_path / "managed")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("TEROK_PYTHON", "")
    assert find_terok_python() is None
    monkeypatch.setenv("TEROK_PYTHON", sys.executable)
    assert find_terok_python() == Path(sys.executable)
    monkeypatch.setenv("TEROK_PYTHON", str(tmp_path / "missing"))
    assert find_terok_python() is None
    # Without the override: the terok on PATH, spelled as in its first line.
    monkeypatch.delenv("TEROK_PYTHON")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    alias = bin_dir / "python3.99"
    alias.symlink_to(sys.executable)
    launcher = bin_dir / "terok"
    launcher.write_text(f"#!{alias} -E\nprint('x')\n")
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert find_terok_python() == alias
    # TEROK_PYTHON naming the same interpreter another way: the launcher's spelling wins.
    monkeypatch.setenv("TEROK_PYTHON", sys.executable)
    assert find_terok_python() == alias
    # TEROK_PYTHON alone, terok not on PATH: the terok command next to it gives the spelling.
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    plain = bin_dir / "python"
    plain.symlink_to(sys.executable)
    monkeypatch.setenv("TEROK_PYTHON", str(plain))
    assert find_terok_python() == alias
    # No terok on PATH: the dashboard's own, once installed.
    monkeypatch.delenv("TEROK_PYTHON")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert find_terok_python() is None
    assert "run `agentDashboard --setup`" in terok_problem()
    managed = tmp_path / "managed" / "bin"
    managed.mkdir(parents=True)
    (managed / "python").symlink_to(sys.executable)
    assert find_terok_python() == managed / "python"


def test_terok_path_names_the_command(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("TEROK_PYTHON")
    alias = tmp_path / "python3.99"
    alias.symlink_to(sys.executable)
    launcher = tmp_path / "terok"
    launcher.write_text(f"#!{alias} -E\nprint('x')\n")
    monkeypatch.setenv("TEROK_PATH", str(launcher))
    # The interpreter exactly as the command's first line spells it, and that command.
    assert find_terok_python() == alias
    assert cli.terok_command() == str(launcher)
    assert terok_problem() is None or "cannot import terok" in terok_problem()
    # It wins over TEROK_PYTHON; an empty TEROK_PYTHON still switches terok off.
    monkeypatch.setenv("TEROK_PYTHON", str(tmp_path / "other"))
    assert find_terok_python() == alias
    monkeypatch.setenv("TEROK_PYTHON", "")
    assert find_terok_python() is None
    monkeypatch.delenv("TEROK_PYTHON")
    # Clear errors: a missing path, and a file that is not a terok command.
    monkeypatch.setenv("TEROK_PATH", str(tmp_path / "missing"))
    assert "TEROK_PATH=" in terok_problem() and "does not exist" in terok_problem()
    (tmp_path / "notes").write_text("hello\n")
    monkeypatch.setenv("TEROK_PATH", str(tmp_path / "notes"))
    assert "is not a terok command" in terok_problem()


def test_terok_chosen_at_setup_is_used_later(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("TEROK_PYTHON")
    alias = tmp_path / "python3.99"
    alias.symlink_to(sys.executable)
    launcher = tmp_path / "terok"
    launcher.write_text(f"#!{alias} -E\nprint('x')\n")
    cli.install.save_command(str(launcher))
    assert find_terok_python() == alias
    assert cli.terok_command() == str(launcher)
    # TEROK_PATH still overrides the saved one; a vanished saved terok is named.
    monkeypatch.setenv("TEROK_PATH", str(tmp_path / "missing"))
    assert find_terok_python() is None
    monkeypatch.delenv("TEROK_PATH")
    launcher.unlink()
    assert find_terok_python() is None
    assert "agentDashboard --setup" in terok_problem() and str(launcher) in terok_problem()
    cli.install.save_command(None)
    assert cli.install.saved_command() is None


def test_terok_setup_errors_name_the_command(monkeypatch, tmp_path):
    (tmp_path / "terok").write_text("#!/bin/sh\n")
    monkeypatch.setenv("TEROK_PYTHON", str(tmp_path / "python"))
    (tmp_path / "python").write_text("")
    message = explain("SetupRequiredError: terok-shield/receipt: inputs changed. Run setup again.")
    assert f"run `{tmp_path / 'terok'} setup` in a terminal" in message
    assert explain("other error") == "other error"


def test_acp_argv_puts_shared_bin_on_path():
    argv = TerokCli(Path("python"), podman="podman").acp_argv(
        "proj-cli-t1", "terok-claude-acp", {"AGENT_DASHBOARD_BIN": "/agentdash/bin"}
    )
    assert argv[:5] == ["podman", "exec", "-i", "-w", "/workspace"]
    assert ["-e", "AGENT_DASHBOARD_BIN=/agentdash/bin"] == argv[5:7]
    assert argv[7] == "proj-cli-t1" and argv[-1] == "terok-claude-acp"
    assert argv[8:10] == ["sh", "-c"] and "AGENT_DASHBOARD_BIN" in argv[10]


def test_terok_runs_with_its_launchers_flags(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    alias = tmp_path / "python3.99"
    alias.symlink_to(sys.executable)
    launcher = tmp_path / "terok"
    launcher.write_text(f"#!{alias} -E\nprint('x')\n")
    monkeypatch.setenv("TEROK_PATH", str(launcher))
    # The launcher's own flags, plus -P; never -I, which would hide the user site.
    assert cli.python_argv(alias) == [str(alias), "-E", "-P"]
    assert cli.python_argv(Path(sys.executable)) == [sys.executable, "-P"]


def test_long_interpreter_paths_in_pips_sh_form(tmp_path):
    alias = tmp_path / "python3.99"
    alias.symlink_to(sys.executable)
    launcher = tmp_path / "terok"
    launcher.write_text(f"#!/bin/sh\n'''exec' \"{alias}\" \"$0\" \"$@\"\n' '''\nprint('x')\n")
    assert cli.launcher_line(launcher) == (alias, [])


def test_incomplete_terok_env_is_named(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("TEROK_PYTHON")
    # A stand-in terok whose dependency is missing, as pip leaves it when it finds that
    # dependency in ~/.local and the dashboard does not see that folder.
    site = tmp_path / "site"
    (site / "terok" / "lib").mkdir(parents=True)
    (site / "terok" / "__init__.py").write_text("")
    (site / "terok" / "lib" / "__init__.py").write_text("")
    (site / "terok" / "lib" / "api.py").write_text("import jinja2_not_installed\n")
    monkeypatch.setenv("PYTHONPATH", str(site))
    launcher = tmp_path / "terok"
    launcher.write_text(f"#!{sys.executable}\n")
    monkeypatch.setenv("TEROK_PATH", str(launcher))
    version, error = cli.terok_check(Path(sys.executable))
    assert version is None and "jinja2_not_installed" in error
    assert "is incomplete" in terok_problem()
    # A Python without terok at all keeps its own message.
    monkeypatch.delenv("PYTHONPATH")
    assert "cannot import terok" in terok_problem()


def test_setup_of_another_terok_stops_the_start(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "setup_status", lambda python: "stale")
    message = cli.setup_problem(Path(sys.executable))
    assert "stale" in message and "agentDashboard --setup" in message
    monkeypatch.setattr(cli, "setup_status", lambda python: "ready")
    assert cli.setup_problem(Path(sys.executable)) is None
    monkeypatch.setattr(cli, "setup_status", lambda python: None)  # older terok: no check
    assert cli.setup_problem(Path(sys.executable)) is None
