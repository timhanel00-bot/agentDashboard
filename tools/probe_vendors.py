"""Record what each vendor's ACP adapter answers to the dashboard's setup requests.

Runs the adapter in a throwaway container of a terok task image (``podman run --rm``, no
network unless ``--network``), sends ``initialize`` and ``session/new`` as the dashboard does and
writes the raw JSON-RPC traffic as a recording (``runtime/terok/recording.py`` format) to
``tests/vendors/fixtures/<vendor>.jsonl``. No prompt is sent, so no tokens are spent.

    python tools/probe_vendors.py IMAGE [--vendor claude|codex|opencode] [--network]

The vendor tests replay these recordings; re-record after an adapter upgrade.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

# The same wrapper commands ``TerokRuntime.open_session`` runs.
COMMANDS = {
    "claude": ["terok-claude-acp"],
    "codex": ["terok-codex-acp"],
    "opencode": ["opencode", "acp"],
}
OUT = Path(__file__).resolve().parents[1] / "tests" / "vendors" / "fixtures"


def initialize_params() -> dict:
    import acp
    from acp import schema

    caps = schema.ClientCapabilities(
        fs=schema.FileSystemCapabilities(read_text_file=False, write_text_file=False),
        terminal=False,
        subagents=schema.SubagentCapabilities(),
    )
    return {
        "protocolVersion": acp.PROTOCOL_VERSION,
        "clientCapabilities": caps.model_dump(by_alias=True, exclude_none=True),
        "clientInfo": {"name": "agentDashboard", "version": "0.1"},
    }


async def probe(image: str, vendor: str, network: bool, timeout: float) -> list[dict]:
    argv = ["podman", "run", "--rm", "-i", "--network", "slirp4netns" if network else "none"]
    argv += ["-w", "/workspace", "--entrypoint", COMMANDS[vendor][0], image, *COMMANDS[vendor][1:]]
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        limit=16 * 1024 * 1024,
    )
    assert proc.stdin and proc.stdout
    lines: list[dict] = [
        {"note": f"{vendor}: initialize and session/new, recorded by tools/probe_vendors.py"}
    ]

    async def call(msg_id: int, method: str, params: dict) -> dict | None:
        msg = {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}
        lines.append({"dir": "send", "msg": msg})
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        await proc.stdin.drain()
        while True:
            raw = await asyncio.wait_for(proc.stdout.readline(), timeout)
            if not raw:
                return None
            try:
                got = json.loads(raw)
            except ValueError:
                continue  # not JSON-RPC (an adapter printing to stdout): ignored as ACP does
            lines.append({"dir": "recv", "msg": got})
            if got.get("id") == msg_id and "method" not in got:
                return got
            if "method" in got and "id" in got:  # a request to us: answer "not supported"
                answer = {
                    "jsonrpc": "2.0",
                    "id": got["id"],
                    "error": {"code": -32601, "message": "not supported by the probe"},
                }
                lines.append({"dir": "send", "msg": answer})
                proc.stdin.write((json.dumps(answer) + "\n").encode())
                await proc.stdin.drain()

    try:
        init = await call(1, "initialize", initialize_params())
        if init and "result" in init:
            await call(2, "session/new", {"cwd": "/workspace", "mcpServers": []})
    except TimeoutError:
        lines.append({"note": f"timed out after {timeout:.0f}s"})
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image")
    parser.add_argument("--vendor", choices=sorted(COMMANDS), action="append")
    parser.add_argument("--network", action="store_true")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for vendor in args.vendor or sorted(COMMANDS):
        lines = asyncio.run(probe(args.image, vendor, args.network, args.timeout))
        path = OUT / f"{vendor}.jsonl"
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
        replies = [x["msg"] for x in lines if x.get("dir") == "recv" and "id" in x["msg"]]
        print(f"{vendor}: {len(lines)} lines, {len(replies)} replies -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
