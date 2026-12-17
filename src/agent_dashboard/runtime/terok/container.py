"""Writes into a terok task's agent-writable directories, done inside its container.

The agent controls every file and symlink in ``/workspace`` and ``/home/dev/.terok`` (on the host
``workspace-dangerous/`` and ``agent-config/``). The host never follows a path there (PLAN.md
7.1): the instructions, the git exclude entry, the Claude skills link and copy embeds are
written by ``podman exec`` as the agent's own user, so a path the agent tampered with resolves
inside the container and can only affect what the agent could change anyway.

Every operation runs one fixed POSIX shell script (``SCRIPT``) with an operation name and its
arguments as positional parameters; nothing from an agent or a file name is ever pasted into
the script text. Copy embeds travel as a tar stream built on the host from the staged,
already-validated copy: only directories and regular files, with fixed relative names, no
links, no device files, no owners and no set-id bits, so unpacking it can create nothing but
plain files below a fresh directory.
"""

from __future__ import annotations

import os
import re
import stat
import tarfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import BinaryIO, Protocol

from agent_dashboard.runtime.base import RuntimeFailure

CONTAINER_USER = "dev"
ARCHIVE_TOP = "payload"
READ_LIMIT = 1024 * 1024

SCRIPT = r"""
set -eu
op=$1
shift
case "$op" in
read)
    # read PATH LIMIT: the file's first LIMIT+1 bytes (nothing if it is not a regular file)
    if [ -f "$1" ]; then head -c "$(($2 + 1))" -- "$1"; fi
    ;;
write)
    # write PATH: replace PATH with stdin; a symlink there is replaced, never written through
    d=$(dirname -- "$1")
    mkdir -p -- "$d"
    t=$(mktemp -- "$d/.agentdash.XXXXXX")
    cat > "$t"
    chmod 644 -- "$t"
    mv -fT -- "$t" "$1"
    ;;
exclude)
    # exclude WORKSPACE PATTERN: add PATTERN to .git/info/exclude of a git checkout
    [ -d "$1/.git" ] || { echo none; exit 0; }
    mkdir -p -- "$1/.git/info"
    if ! grep -qxF -- "$2" "$1/.git/info/exclude" 2>/dev/null; then
        printf '%s\n' "$2" >> "$1/.git/info/exclude"
    fi
    echo excluded
    ;;
link-skills)
    # link-skills WORKSPACE TARGET: .agents/skills -> TARGET, unless the checkout has its own
    [ -d "$1/.git" ] || { echo none; exit 0; }
    if [ -e "$1/.agents/skills" ] || [ -L "$1/.agents/skills" ]; then echo exists; exit 0; fi
    mkdir -p -- "$1/.agents"
    ln -s -- "$2" "$1/.agents/skills"
    echo linked
    ;;
put)
    # put DIR CANDIDATE...: unpack the tar on stdin (one top entry 'payload') as DIR/<first
    # free candidate>; prints the path
    d=$1
    shift
    mkdir -p -- "$d"
    for c in "$@"; do
        if [ ! -e "$d/$c" ] && [ ! -L "$d/$c" ]; then
            t=$(mktemp -d -- "$d/.agentdash.XXXXXX")
            tar -x --no-same-owner --no-same-permissions --no-overwrite-dir -f - -C "$t"
            mv -T -- "$t/payload" "$d/$c"
            rmdir -- "$t"
            printf '%s\n' "$d/$c"
            exit 0
        fi
    done
    echo "no free name in $d" >&2
    exit 3
    ;;
put-at)
    # put-at TARGET: unpack the tar on stdin (one top entry 'payload'); a tree is merged into
    # the folder TARGET (its files replace files of the same name), a file replaces TARGET
    d=$(dirname -- "$1")
    mkdir -p -- "$d"
    t=$(mktemp -d -- "$d/.agentdash.XXXXXX")
    tar -x --no-same-owner --no-same-permissions -f - -C "$t"
    if [ -d "$t/payload" ]; then
        mkdir -p -- "$1"
        cp -R --remove-destination -T -- "$t/payload" "$1" || { rm -rf -- "$t"; exit 4; }
        rm -rf -- "$t"
    else
        mv -fT -- "$t/payload" "$1"
        rmdir -- "$t"
    fi
    printf '%s\n' "$1"
    ;;
run)
    # run DIR COMMAND: run COMMAND with sh in DIR; its output on stdout, on failure its last
    # lines on stderr
    out=$(cd -- "$1" && sh -c "$2" 2>&1) && rc=0 || rc=$?
    if [ "$rc" -ne 0 ]; then
        printf '%s\n' "$out" | tail -n 20 >&2
        exit "$rc"
    fi
    printf '%s\n' "$out"
    ;;
remove)
    # remove PATH: delete a file or tree (rm does not follow symlinks)
    rm -rf -- "$1"
    ;;
*)
    echo "unknown operation $op" >&2
    exit 2
    ;;
esac
"""

Feed = Callable[[BinaryIO], None]


class Exec(Protocol):
    def __call__(
        self, container: str, argv: list[str], *, user: str, feed: Feed | None, timeout: float
    ) -> Awaitable[tuple[int, bytes, bytes]]: ...


def script_argv(op: str, *args: str) -> list[str]:
    return ["sh", "-c", SCRIPT, "agentdash", op, *args]


class ContainerFiles:
    """File operations in one running container, through ``exec`` (``TerokCli.exec``)."""

    def __init__(self, exec_: Exec, container: str, timeout: float = 120) -> None:
        self._exec = exec_
        self.container = container
        self.timeout = timeout

    async def _run(
        self, op: str, *args: str, feed: Feed | None = None, timeout: float | None = None
    ) -> bytes:
        code, out, err = await self._exec(
            self.container,
            script_argv(op, *args),
            user=CONTAINER_USER,
            feed=feed,
            timeout=timeout or self.timeout,
        )
        if code != 0:
            detail = err.decode(errors="replace").strip()[-500:] or f"exit code {code}"
            raise RuntimeFailure(f"{op} in container {self.container} failed: {detail}")
        return out

    async def read(self, path: str, limit: int = READ_LIMIT) -> bytes | None:
        """The file's content, or None when it is larger than ``limit``."""
        data = await self._run("read", path, str(limit))
        return None if len(data) > limit else data

    async def write(self, path: str, data: bytes) -> None:
        await self._run("write", path, feed=lambda handle: handle.write(data))

    async def exclude(self, workspace: str, pattern: str) -> bool:
        return (await self._run("exclude", workspace, pattern)).strip() == b"excluded"

    async def link_skills(self, workspace: str, target: str) -> str:
        return (await self._run("link-skills", workspace, target)).decode().strip()

    async def put(self, directory: str, candidates: list[str], source: Path) -> str:
        """Unpack the staged ``source`` (file or tree) as ``directory/<free candidate>``."""
        for name in candidates:
            _check_name(name)
        out = await self._run(
            "put",
            directory,
            *candidates,
            feed=lambda handle: write_archive(source, handle),
            timeout=max(self.timeout, 1800),
        )
        return out.decode(errors="replace").strip().splitlines()[-1]

    async def put_at(self, target: str, source: Path) -> str:
        """Unpack the staged ``source`` at ``target``: a tree merged into that folder, a file
        in its place."""
        out = await self._run(
            "put-at",
            target,
            feed=lambda handle: write_archive(source, handle),
            timeout=max(self.timeout, 1800),
        )
        return out.decode(errors="replace").strip().splitlines()[-1]

    async def run(self, directory: str, command: str, timeout: float = 600) -> str:
        """Run ``command`` in ``directory``; its output (the last 4000 characters)."""
        out = await self._run("run", directory, command, timeout=timeout)
        return out.decode(errors="replace")[-4000:]

    async def remove(self, path: str) -> None:
        await self._run("remove", path)


def _check_name(name: str) -> None:
    if not name or name in (".", "..") or "/" in name or "\x00" in name or name.startswith("-"):
        raise RuntimeFailure(f"invalid embed name {name!r}")


def candidates(name: str, count: int = 50) -> list[str]:
    """``name``, ``stem-2.suffix``, ... with characters a shell or tar might misread removed."""
    clean = re.sub(r"[^A-Za-z0-9._ +=@,-]+", "-", name).strip(" .-") or "embed"
    clean = clean[:200]
    stem, suffix = Path(clean).stem or clean, Path(clean).suffix
    return [clean] + [f"{stem}-{n}{suffix}" for n in range(2, count + 1)]


def write_archive(source: Path, handle: BinaryIO) -> None:
    """Stream ``source`` as a tar whose only top entry is ``payload``.

    Only directories and regular files go in (symlinks and special files of the stage are
    skipped), every member gets a plain relative name, owner 0 without names, mode 0755/0644
    and no set-id bits, so the archive cannot create links, devices or paths outside the
    directory it is unpacked into.
    """
    now = int(time.time())
    with tarfile.open(fileobj=handle, mode="w|", format=tarfile.PAX_FORMAT) as tar:

        def add(path: Path, arcname: str) -> None:
            info = os.lstat(path)
            member = tarfile.TarInfo(arcname)
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.mtime = int(info.st_mtime) if info.st_mtime > 0 else now
            if stat.S_ISDIR(info.st_mode):
                member.type = tarfile.DIRTYPE
                member.mode = 0o755
                tar.addfile(member)
                with os.scandir(path) as it:
                    children = sorted(it, key=lambda e: e.name)
                for child in children:
                    if child.name in (".", "..") or "/" in child.name:
                        continue
                    add(Path(child.path), f"{arcname}/{child.name}")
            elif stat.S_ISREG(info.st_mode):
                member.type = tarfile.REGTYPE
                member.mode = 0o755 if info.st_mode & 0o111 else 0o644
                member.size = info.st_size
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
                with os.fdopen(fd, "rb") as data:
                    tar.addfile(member, data)
            # symlinks, sockets, FIFOs and devices are left out

        add(Path(source), ARCHIVE_TOP)
