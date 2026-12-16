"""``python -m agent_dashboard [--port N] [--dev]`` (used by ``bin/agentDashboard``)."""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys

import uvicorn

from agent_dashboard.config import DEFAULT_HOST, DEFAULT_PORT, PROJECT_ROOT, is_loopback_host
from agent_dashboard.runtime.terok.cli import setup_problem, terok_problem, version_warning


def setup() -> int:
    """Reuse the user's terok (TEROK_PATH, TEROK_PYTHON, PATH); without one, install the
    pinned terok into the dashboard's own venv. Then run that terok's ``terok setup``, unless
    terok itself reports its setup as current (a terok whose containers already run needs
    none)."""
    from agent_dashboard.runtime.terok import install  # noqa: PLC0415
    from agent_dashboard.runtime.terok.cli import (  # noqa: PLC0415
        find_terok_python,
        setup_status,
        terok_command,
        version_warning,
    )

    python = find_terok_python()
    named = os.environ.get("TEROK_PATH") or os.environ.get("TEROK_PYTHON")
    if python is None and (named or install.saved_command()):
        # TEROK_PATH or TEROK_PYTHON names no terok, or the saved one is gone.
        print(f"agentDashboard: terok cannot be used: {terok_problem()}.")
        return 2
    if python is not None and python != install.managed_python():
        problem = terok_problem()
        if problem:
            print(f"agentDashboard: terok cannot be used: {problem}.")
            return 2
        command = terok_command(python)
        print(f"reusing your terok: {command}")
        warning = version_warning(python)
        if warning:
            print(f"note: {warning}")
        if os.path.isfile(command):
            install.save_command(os.path.abspath(command))
            print("saved it: later starts use this terok without TEROK_PATH")
    else:
        command = str(install.install())
        install.save_command(None)
        python = install.managed_python()
    status = setup_status(python)
    if status == "ready":
        print("terok's setup is current; `terok setup` is not needed")
        return _smoke_test(python)
    print(f"terok's setup is {status or 'not readable'}: running {command} setup")
    done = subprocess.run([command, "setup"], check=False)
    if done.returncode != 0:
        print(
            f"agentDashboard: `{command} setup` failed; run it again to see why.", file=sys.stderr
        )
        return done.returncode
    return _smoke_test(python)


def _smoke_test(python) -> int:
    """One real terok call, run exactly as the dashboard runs terok."""
    from agent_dashboard.runtime.terok.cli import HELPER, python_argv  # noqa: PLC0415

    done = subprocess.run(
        [*python_argv(python), str(HELPER), "projects"],
        capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    if done.returncode != 0 or '"ok": true' not in done.stdout:
        last = (done.stdout.strip() or done.stderr.strip()).splitlines()[-1:] or ["no output"]
        print(f"agentDashboard: terok does not run as the dashboard runs it: {last[0]}")
        return 2
    print("terok is ready; start the dashboard with: agentDashboard")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentDashboard")
    parser.add_argument("--host", default=DEFAULT_HOST, help="loopback address only")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--dev", action="store_true", help="reload the backend on changes (run `npm run dev` too)"
    )
    parser.add_argument("--log-level", default="info")
    parser.add_argument(
        "--fake",
        action="store_true",
        help="run without terok: agents get scripted replies only (for trying things out)",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="install the dashboard's own terok (pinned version) and run its `terok setup`",
    )
    args = parser.parse_args(argv)
    if args.setup:
        return setup()
    if args.fake:
        os.environ["TEROK_PYTHON"] = ""
    problem = terok_problem()
    if problem:
        print(f"agentDashboard: terok cannot be used: {problem}.", file=sys.stderr)
        print("To try the dashboard without terok, start it with --fake.", file=sys.stderr)
        return 2
    unready = None if args.fake else setup_problem()
    if unready:
        print(f"agentDashboard: {unready}.", file=sys.stderr)
        return 2
    warning = None if args.fake else version_warning()
    if warning:
        print(f"note: {warning}", file=sys.stderr)
    if not is_loopback_host(args.host):
        parser.error(f"refusing to bind to non-loopback address {args.host}")
    logging.basicConfig(level=args.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")
    if args.dev:
        print(f"dev mode: backend on http://{args.host}:{args.port}, frontend via `npm run dev`")
    uvicorn.run(
        "agent_dashboard.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.dev,
        reload_dirs=[str(PROJECT_ROOT / "src")] if args.dev else None,
        log_level=args.log_level,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
