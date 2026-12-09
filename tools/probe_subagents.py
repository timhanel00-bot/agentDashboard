#!/usr/bin/env python3
"""Record the raw ACP traffic of a live Claude session that spawns subagents (PLAN.md 11.4.1).

Run it once the credential vault is unlocked, against a running task of the test project
``agent-dashboard-test`` (start any agent there from the dashboard; this script never starts,
stops or changes a task). It opens its own ACP session in that container, so the dashboard's
session of the agent is not touched:

    podman ps --format '{{.Names}}' | grep agent-dashboard-test     # find the container
    ~/.local/share/agentDashboard/venv/bin/python tools/probe_subagents.py --container <name>

For each mode (``native``: with the ``subagents`` client capability; ``legacy``: without) it
prompts the scenario of PLAN.md 11.4.1, answers every permission request with "allow once",
steers one message into the held turn while a background subagent runs, waits for every
subagent to end, and writes

    <out>/<mode>.jsonl          the raw JSON-RPC, in the recording format of
                                ``runtime/terok/recording.py`` (drop it into
                                ``tests/runtime_terok/fixtures/subagents/`` as a fixture)
    <out>/<mode>.events.txt     what the dashboard makes of it (the normalized events)

Exit code 0 when both modes ran; read the ``.events.txt`` files to check the mapping.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dashboard.runtime.terok.cli import TerokCli  # noqa: E402
from agent_dashboard.runtime.terok.recording import load, replay  # noqa: E402
from agent_dashboard.runtime.terok.session import TerokSession  # noqa: E402

SCENARIO = (
    "This is a test of subagents. Use your Agent tool exactly as follows. "
    "1) Launch two background agents (run_in_background: true). The first, named counter, must "
    "itself launch one foreground agent that runs `ls /workspace` with Bash and reports the "
    "number of entries; counter then reports that number. The second, named host, runs "
    "`cat /etc/hostname` with Bash and reports it. "
    "2) Then launch one foreground agent that runs `echo probe > /tmp/probe.txt` with Bash and "
    "reports done. 3) Wait for all agents and summarise their answers in one line each."
)
STEER = "While they run: also tell the agent named host to add the word 'steered' to its answer."


async def probe(argv: list[str], mode: str, out: Path, timeout: float) -> None:
    raw = out / f"{mode}.jsonl"
    with raw.open("w") as log:
        log.write(json.dumps({"note": f"live capture, mode {mode}, {time.ctime()}"}) + "\n")

        def observe(event) -> None:  # noqa: ANN001 - acp StreamEvent
            direction = "send" if event.direction.value == "outgoing" else "recv"
            log.write(json.dumps({"dir": direction, "msg": event.message}) + "\n")
            log.flush()

        session = TerokSession(argv, subagents=mode == "native", observers=[observe])
        await session.start(None)
        print(f"[{mode}] session {session.session_id}, steering: {session.can_steer}")
        working: set[str] = set()
        steered = False

        async def watch() -> None:
            nonlocal steered
            async for event in session.events():
                data = event.data
                if event.kind == "subagent_started":
                    working.add(data["subagent"])
                elif event.kind == "subagent_finished":
                    working.discard(data["subagent"])
                elif event.kind in ("permission_request", "subagent_event"):
                    inner = data.get("event", {"kind": event.kind, "data": data})
                    if inner["kind"] == "permission_request":
                        print(f"[{mode}] allowing: {inner['data'].get('title')}")
                        await session.respond_permission(inner["data"]["id"], "allow")
                if not steered and data.get("background") and session._turn is not None:
                    steered = True
                    print(f"[{mode}] steering into the held turn: {await session.steer(STEER)}")

        watcher = asyncio.create_task(watch())
        try:
            stop = await asyncio.wait_for(session.prompt(SCENARIO), timeout)
            print(f"[{mode}] prompt returned: {stop}; subagents still working: {len(working)}")
            deadline = time.monotonic() + timeout
            while working and time.monotonic() < deadline:  # noqa: ASYNC110
                await asyncio.sleep(1)
            await asyncio.sleep(3)
        finally:
            await session.close()
            watcher.cancel()
    result = replay(load(raw))
    with (out / f"{mode}.events.txt").open("w") as f:
        for event in result.events:
            f.write(f"{event.kind} {json.dumps(event.data)[:400]}\n")
        f.write(f"skipped (unparseable) notifications: {len(result.skipped)}\n")
    print(f"[{mode}] wrote {raw} and {mode}.events.txt")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--container", required=True, help="running task container")
    parser.add_argument("--wrapper", default="terok-claude-acp")
    parser.add_argument("--out", type=Path, default=Path.cwd() / "subagent-probe")
    parser.add_argument("--modes", default="native,legacy")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    argv = TerokCli(Path(sys.executable)).acp_argv(args.container, args.wrapper, {})
    for mode in args.modes.split(","):
        asyncio.run(probe(argv, mode.strip(), args.out, args.timeout))
    return 0


if __name__ == "__main__":
    sys.exit(main())
