"""Find Apptainer on a machine's host (docs/compute-bridge.md, "Finding Apptainer").

The gateway runs its helper as ``bash <script>`` over a non-login SSH session, where a site's
modules and Spack do not exist. It evaluates the lines of ``provision-env`` in that shell under
``set -euo pipefail``. The script here tries candidates exactly that way, one fresh ``bash`` each,
and reports the first one that gives a working ``apptainer``. It writes nothing itself; modules
and Spack may keep caches of their own in the home directory, as for any login.

Everything the host answers is untrusted: an answer counts only behind a marker drawn for this
run (login shells print banners), and paths and names only when they match a strict pattern.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import shlex
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path

from agent_dashboard.bridge import ssh_config
from agent_dashboard.bridge.gateway import GatewayFiles, TargetConfig
from agent_dashboard.bridge.models import RuntimeSearch

TIMEOUT_S = 60
MAX_OUTPUT = 256 * 1024

# (argv, stdin, timeout) -> (exit code, None after a timeout; stdout; stderr)
Run = Callable[[list[str], str, float], Awaitable[tuple[int | None, str, str]]]

_PATH = re.compile(r"(?:/[A-Za-z0-9._+@-]+)+")
_MODULE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._+-]*/)*apptainer(?:/[A-Za-z0-9][A-Za-z0-9._+-]*)?")
_VERSION = re.compile(r"[0-9]+(?:\.[0-9A-Za-z+~_-]+)+")
_PIN = re.compile(r"SHA256:[A-Za-z0-9+/]{43}=?")

# What one candidate runs in: the gateway's own loop over the lines (``apply_provision_env``).
_TRY = r"""
set -euo pipefail
apply() {
    local LINE
    while IFS= read -r LINE; do
        [ -n "$LINE" ] || continue
        eval "$LINE"
    done <<< "$1"
}
apply "$1"
if [ "$3" = avail ]; then module -t avail apptainer 2>&1 || :; exit 0; fi
V=$(apptainer --version)
[[ $V =~ version\ ([0-9]+)(\.[^[:space:]]+) ]]
[ "${BASH_REMATCH[1]}" -ge 1 ]
printf '\n%s version %s\n' "$2" "${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
"""

_LOGIN = r"""
printf "\n%s lmod %s\n" "$1" "${LMOD_PKG:-}"
printf "\n%s home %s\n" "$1" "${MODULESHOME:-}"
printf "\n%s spack %s\n" "$1" "${SPACK_ROOT:-$(type -P spack)}"
"""

# __ROOT__ is empty; the tests give it a directory of their own.
_SCRIPT = r"""
M=__MARK__ R=__ROOT__
TRY=__TRY__
LOGIN=__LOGIN__
say() { printf '\n%s %s\n' "$M" "$*"; }
limited() {
    if command -v timeout >/dev/null 2>&1; then timeout "$@"; else shift; "$@"; fi
}
# try SECONDS LINES: a fresh shell as the gateway's; prints the version and succeeds, or fails.
try() { limited "$1" bash -c "$TRY" try "$2" "$M" run </dev/null 2>/dev/null; }
avail() {
    limited 10 bash -c "$TRY" try "$1" "$M" avail </dev/null 2>/dev/null | while IFS= read -r L; do
        L=${L%%(*}; L=${L%%<*}; L=${L%"${L##*[![:space:]]}"}
        case $L in *apptainer|*apptainer/*) printf '%s\n' "${L%/}" ;; esac
    done | head -n 40
}
main() {
    local NL=$'\n' OUT F N I D P NAMES SEEN=" " LMOD="" HOMEDIR="" SPACK=""
    say start
    command -v docker >/dev/null 2>&1 && say docker
    command -v sbatch >/dev/null 2>&1 && say slurm
    if OUT=$(try 10 ""); then say found path; printf '%s\n' "$OUT"; return; fi
    for D in "$R/usr/local/bin" "$R/opt/apptainer/bin" "$R"/opt/apptainer/*/bin \
        "$R/usr/local/apptainer/bin" "$HOME/.local/bin" "$HOME/apptainer/bin" "$HOME/bin"; do
        [ -x "$D/apptainer" ] || continue
        if OUT=$(try 10 "export PATH=$D:\$PATH"); then
            say found folder "$D"; printf '%s\n' "$OUT"; return
        fi
    done
    say searched path
    while read -r P N I; do
        [ "$P" = "$M" ] && [[ $I =~ ^/[A-Za-z0-9._/+@-]+$ ]] || continue
        case $N in lmod) LMOD=$I ;; home) HOMEDIR=$I ;; spack) SPACK=${I%/bin/spack} ;; esac
    done < <(limited 10 bash -lc "$LOGIN" login "$M" </dev/null 2>/dev/null)
    for F in "$R/etc/profile.d/lmod.sh" "$R/etc/profile.d/z00_lmod.sh" \
        "$R/etc/profile.d/modules.sh" "$R"/etc/profile.d/*module*.sh \
        "$R/usr/share/lmod/lmod/init/bash" "$R"/usr/share/lmod/*/init/bash \
        "$R/usr/share/modules/init/bash" "$R/usr/share/Modules/init/bash" \
        "$LMOD/init/bash" "$HOMEDIR/init/bash"; do
        [ "$SECONDS" -lt 30 ] || break
        [ -r "$F" ] || continue
        case $SEEN in *" $F "*) continue ;; esac
        SEEN="$SEEN$F "
        say tried "$F"
        if OUT=$(try 10 "source $F${NL}module load apptainer >&2"); then
            say found module "$F" apptainer; printf '%s\n' "$OUT"
            avail "source $F" | while IFS= read -r N; do say module "$N"; done
            return
        fi
        NAMES=$(avail "source $F")
        I=0
        for N in $NAMES; do
            [[ $N =~ ^[A-Za-z0-9._/+-]+$ ]] && [ "$((I += 1))" -le 3 ] || continue
            if OUT=$(try 10 "source $F${NL}module load $N >&2"); then
                say found module "$F" "$N"; printf '%s\n' "$OUT"
                for N in $NAMES; do say module "$N"; done
                return
            fi
        done
    done
    say searched module
    P=$(type -P spack) || P=""
    for D in "${P%/bin/spack}" "${SPACK_ROOT:-}" "$HOME/spack" "$R/opt/spack" "$SPACK"; do
        [ -n "$D" ] && [ -x "$D/bin/spack" ] && [ -r "$D/share/spack/setup-env.sh" ] || continue
        case $SEEN in *" $D "*) continue ;; esac
        SEEN="$SEEN$D "
        say tried "$D"
        OUT=$(limited 15 "$D/bin/spack" find --format '{name}' apptainer </dev/null 2>/dev/null) \
            || continue
        case $OUT in *apptainer*) ;; *) continue ;; esac
        for N in "" "--first "; do
            if OUT=$(try 20 "source $D/share/spack/setup-env.sh${NL}spack load ${N}apptainer >&2")
            then say found spack "$D" $N; printf '%s\n' "$OUT"; return; fi
        done
    done
    say searched spack
}
main </dev/null
"""


def script(mark: str, root: str = "") -> str:
    text = _SCRIPT
    for name, value in (("MARK", mark), ("ROOT", root), ("TRY", _TRY), ("LOGIN", _LOGIN)):
        text = text.replace(f"__{name}__", shlex.quote(value), 1)
    return text


def _path(text: str) -> str:
    """``text`` when it is a plain absolute path, else ''."""
    plain = len(text) <= 300 and _PATH.fullmatch(text) and ".." not in text.split("/")
    return text if plain else ""


def module_names(names: list[str]) -> list[str]:
    """Names of Apptainer modules that may go into a setup line."""
    return [n for n in dict.fromkeys(names) if len(n) <= 120 and _MODULE.fullmatch(n)]


def _found(words: list[str]) -> tuple[str, list[str]] | None:
    """The source and its setup lines, from a ``found`` answer; None when it is not plain."""
    match words:
        case ["path"]:
            return "path", []
        case ["folder", folder] if _path(folder):
            return "folder", [f"export PATH={shlex.quote(folder)}:$PATH"]
        case ["module", init, name] if _path(init) and module_names([name]):
            return "module", [f"source {shlex.quote(init)}", f"module load {name} >&2"]
        case ["spack", root, *first] if _path(root) and first in ([], ["--first"]):
            load = " ".join(["spack load", *first, "apptainer >&2"])
            return "spack", [f"source {shlex.quote(root + '/share/spack/setup-env.sh')}", load]
    return None


def parse(out: str, mark: str) -> RuntimeSearch | None:
    """What the script said, also when it was cut off; None when it did not start."""
    said = [line.split()[1:] for line in out.splitlines() if line.startswith(f"{mark} ")]
    if ["start"] not in said:
        return None
    result, modules = RuntimeSearch(), []
    for words in said:
        match words:
            case ["docker"]:
                result.docker = True
            case ["slurm"]:
                result.slurm = True
            case ["searched", step] if step in ("path", "module", "spack"):
                result.searched.append(step)  # type: ignore[arg-type]
            case ["tried", path] if _path(path):
                result.tried.append(path)
            case ["module", name]:
                modules.append(name)
            case ["version", version] if _VERSION.fullmatch(version):
                result.version = version[:60]
            case ["found", *rest]:
                if found := _found(rest):
                    result.source, result.lines = found  # type: ignore[assignment]
                else:
                    result.problem = (
                        "It was found under a name with unusual characters, which the dashboard "
                        "does not write into a command."
                    )
    result.modules = module_names(modules)
    return result


def ssh_argv(files: GatewayFiles, cfg: TargetConfig) -> list[str]:
    """``ssh`` to the machine as the gateway resolves it (its SSH configuration and alias), that
    never asks, forwards or runs anything on this computer, and leaves no connection behind."""
    config = ssh_config.configured(files)
    options = {
        "BatchMode": "yes",
        "ConnectTimeout": "10",
        "ControlMaster": "no",
        "ControlPersist": "no",
        "ClearAllForwardings": "yes",
        "ForwardAgent": "no",
        "ForwardX11": "no",
        "PermitLocalCommand": "no",
        "RemoteCommand": "none",
        "RequestTTY": "no",
        "UpdateHostKeys": "no",
        "LogLevel": "ERROR",
    }
    if _PIN.fullmatch(cfg.host_pin):
        # The key the user confirmed for this machine, instead of known_hosts.
        options |= {
            "StrictHostKeyChecking": "yes",
            "UserKnownHostsFile": "/dev/null",
            "GlobalKnownHostsFile": "/dev/null",
            "KnownHostsCommand": f'/bin/sh -c \'[ "$1" = {cfg.host_pin} ] && '
            'printf "%%s %%s %%s\\n" "$2" "$3" "$4"\' sh %f %H %t %K',
        }
    argv = ["ssh", *(["-F", str(Path(config).expanduser())] if config else [])]
    for key, value in options.items():
        argv += ["-o", f"{key}={value}"]
    return [*argv, "--", cfg.host, "bash -s"]


async def run(argv: list[str], stdin: str, timeout: float) -> tuple[int | None, str, str]:
    """Run ``argv`` without a terminal, so that nothing it starts can ask for a password."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        env={**os.environ, "SSH_ASKPASS_REQUIRE": "never"},
    )
    assert proc.stdin and proc.stdout and proc.stderr
    out, err = bytearray(), bytearray()

    async def read(stream: asyncio.StreamReader, into: bytearray) -> None:
        while chunk := await stream.read(65536):
            into += chunk[: max(0, MAX_OUTPUT - len(into))]

    async def talk() -> None:
        with contextlib.suppress(ConnectionError):
            proc.stdin.write(stdin.encode())
            await proc.stdin.drain()
        proc.stdin.close()
        await asyncio.gather(read(proc.stdout, out), read(proc.stderr, err))
        await proc.wait()

    code: int | None = None
    try:
        await asyncio.wait_for(talk(), timeout)
        code = proc.returncode
    except TimeoutError:
        pass
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    return code, out.decode(errors="replace"), err.decode(errors="replace")


async def search(files: GatewayFiles, cfg: TargetConfig, run: Run = run) -> RuntimeSearch:
    """Look for Apptainer on the machine's host. A failure is a result with ``problem``."""
    if not cfg.host:
        return RuntimeSearch(problem="The machine has no SSH host in its configuration.")
    mark = f"agentdash-{secrets.token_hex(8)}"
    try:
        code, out, err = await run(ssh_argv(files, cfg), script(mark), TIMEOUT_S)
    except (OSError, ValueError) as exc:
        return RuntimeSearch(problem=f"The dashboard could not start ssh: {exc}")
    result = parse(out, mark)
    if result is None:
        return RuntimeSearch(problem=_no_login(code, err, cfg))
    if code is None and not result.source and not result.problem:
        result.problem = f"The host took longer than {TIMEOUT_S} seconds."
    return result


def _no_login(code: int | None, err: str, cfg: TargetConfig) -> str:
    """Why the script never ran."""
    low = err.lower()
    if code is None:
        return f"{cfg.host} did not answer within {TIMEOUT_S} seconds."
    if "permission denied" in low or "authentication" in low:
        why = "a one-time code" if cfg.interactive_auth else "a password or a code"
        return f"The login needs {why}, which the dashboard cannot give for this search."
    if "host key" in low:
        return (
            f"ssh does not know the host key of {cfg.host} yet, or it changed. Log in once with "
            f"`ssh {cfg.host}` in a terminal."
        )
    lines = [line.strip() for line in err.splitlines() if line.strip()]
    last = "".join(c for c in lines[-1] if c.isprintable())[:300] if lines else ""
    return f"The dashboard could not log in to {cfg.host}" + (f": {last}" if last else ".")
