"""Where a copied file or folder lands in an agent's environment (``Embed.destination``).

A destination is written ``~/...`` (the agent's home) or ``/workspace/...``; ``/home/dev/...``
is read as ``~/...``. It is normalised to one of those two forms, so a runtime maps it to its
own layout (terok: ``/home/dev`` and ``/workspace`` in the container; the fake runtime: folders
below the agent's directory). Refused: anything that leaves those roots (``..``), the
dashboard's own folder ``~/.terok`` (instructions, mailbox), and paths a runtime shares between
agents (``Runtime.shared_paths``, e.g. terok's CLI config mounts such as ``~/.claude``).
"""

from __future__ import annotations

import posixpath

HOME = "~"
WORKSPACE = "/workspace"
CONTAINER_HOME = "/home/dev"
# The dashboard's own folder in every agent's home: instructions and the mailbox.
RESERVED = ("~/.terok",)


class DestinationRefused(ValueError):
    pass


def normalise(path: str) -> str:
    """``~``, ``~/a/b`` or ``/workspace[/a/b]``; raises ``DestinationRefused``."""
    text = path.strip()
    if not text or "\x00" in text or "\n" in text or len(text) > 1000:
        raise DestinationRefused("give a path such as ~/.gitconfig or /workspace/tools")
    if text == CONTAINER_HOME or text.startswith(CONTAINER_HOME + "/"):
        text = HOME + text[len(CONTAINER_HOME) :]
    if text == HOME or text.startswith(HOME + "/"):
        root, rest = HOME, text[len(HOME) :]
    elif text == WORKSPACE or text.startswith(WORKSPACE + "/"):
        root, rest = WORKSPACE, text[len(WORKSPACE) :]
    else:
        raise DestinationRefused(f"{path!r}: put it below ~/ (the agent's home) or /workspace/")
    if any(part == ".." for part in rest.split("/")):
        raise DestinationRefused(f"{path!r}: no '..' in a destination")
    rest = posixpath.normpath("/" + rest.strip("/")) if rest.strip("/") else ""
    result = root + (rest if rest != "/" else "")
    for reserved in RESERVED:
        if inside(result, reserved):
            raise DestinationRefused(f"{path!r}: {reserved} belongs to the dashboard")
    return result


def inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def overlaps(path: str, root: str) -> bool:
    """``path`` is ``root``, inside it, or holds it (a tree merged into ``~`` reaches
    ``~/.claude`` when it has such a folder; ``check_tree`` tells)."""
    return inside(path, root) or inside(root, path)


def refuse_shared(path: str, shared: list[str], tree_entries: list[str] | None = None) -> None:
    """Refuse ``path`` when it lies in one of the runtime's ``shared`` paths (written
    ``~/...``), or when a tree merged into it (its relative entries ``tree_entries``) would."""
    for root in [*RESERVED, *shared]:
        if inside(path, root):
            raise DestinationRefused(
                f"{path} is shared by every agent ({root}); a copy there would change it for all"
            )
        if tree_entries is not None and inside(root, path):
            rel = root[len(path) :].strip("/") if path != root else ""
            if any(inside(entry, rel) for entry in tree_entries):
                raise DestinationRefused(
                    f"the folder would put files into {root}, which every agent shares"
                )


def container_path(destination: str) -> str:
    """The terok container path of a normalised destination."""
    if destination == HOME or destination.startswith(HOME + "/"):
        return CONTAINER_HOME + destination[len(HOME) :]
    return destination
