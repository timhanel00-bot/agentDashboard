"""``python -m agent_dashboard [--port N] [--dev]`` (used by ``bin/agentDashboard``)."""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from agent_dashboard.config import DEFAULT_HOST, DEFAULT_PORT, PROJECT_ROOT, is_loopback_host


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentDashboard")
    parser.add_argument("--host", default=DEFAULT_HOST, help="loopback address only")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--dev", action="store_true", help="reload the backend on changes (run `npm run dev` too)"
    )
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)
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
