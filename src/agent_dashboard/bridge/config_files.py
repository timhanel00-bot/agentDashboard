"""The gateway's TOML files as text: what the editor of the Compute view reads and writes.

Only ``config.toml`` and the files it includes, and of those only regular ``.toml`` files whose
resolved path lies in the gateway's configuration directory. The token store, the operator token
and every file the configuration names as a key are refused, also behind a link, a hard link or
an ``include``. A file is named by its entry in ``listing``; a path in a request is never opened.

Two things of a file do not leave this computer's disk: the ``[clients."agentdash-…"]`` blocks
the dashboard writes for its tasks are taken out of the text (``View.blocks``) and go back as
they are on disk when it is saved, so the editor can neither change nor lose one, also one that
was added meanwhile. Tokens and hashes of other clients are replaced by ``"<hidden id>"``; the id
belongs to the value, so it stands for the same one wherever the line is moved.

The editor knows no keys: ``HostSetup.check_config`` runs the gateway's own loader on a temporary
copy (``staged``), and that decides.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
import tempfile
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_dashboard.bridge import clients, slurm
from agent_dashboard.bridge.gateway import GatewayFiles, _merge

MAX_BYTES = 1024 * 1024
# Read by the gateway for every request; everything else outside targets and clients is taken
# over when it starts ([ssh], [sessions], [auth] token_file, the address, enrollment).
LIVE = {("server", "exec_timeout"), ("server", "request_timeout")}


class EditError(ValueError):
    """The text cannot be saved; ``line`` counts from 1 (None: not about one line)."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.line = line


class NotEditable(Exception):
    """The file is not one the dashboard opens; the message says why."""


@dataclass(frozen=True)
class ConfigFile:
    # Relative to the configuration directory; the whole path for a file elsewhere.
    name: str
    path: Path
    reason: str = ""  # why it cannot be opened here ("": it can)
    targets: tuple[str, ...] = ()


# ---------------------------------------------------------------------- which files


def _parse(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except ValueError:
        return {}


def _includes(data: dict[str, Any], folder: Path) -> list[tuple[str, Path]]:
    """``include`` entries and where computeMCP looks for them (no ``~``, no patterns)."""
    entries = data.get("include")
    found = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, str):
            found.append((entry, (folder / entry).resolve()))
    return found


def _folder(files: GatewayFiles, path: Path) -> Path:
    """Where relative includes of ``path`` start. ``config.toml`` may be a link: its includes are
    still looked for next to the link."""
    return files.directory.resolve() if path == files.config.resolve() else path.parent


def _walk(files: GatewayFiles, changed: dict[Path, str]) -> Iterator[tuple[Path, str, dict]]:
    """Every file of the configuration with its text, included ones first. Files that are
    missing or no text are left out."""
    seen: set[Path] = set()

    def visit(path: Path) -> Iterator[tuple[Path, str, dict]]:
        if path in seen:
            return
        seen.add(path)
        try:
            text = changed[path] if path in changed else path.read_text()
        except (OSError, ValueError):
            return
        data = _parse(text)
        for _, child in _includes(data, _folder(files, path)):
            yield from visit(child)
        yield path, text, data

    yield from visit(files.config.resolve())


def merged(files: GatewayFiles, changed: dict[Path, str] | None = None) -> dict[str, Any]:
    """The whole configuration as one table; files that do not parse count as empty."""
    out: dict[str, Any] = {}
    for _, _, data in _walk(files, changed or {}):
        _merge(out, {k: v for k, v in data.items() if k != "include"})
    return out


def _secrets(files: GatewayFiles) -> set[Path]:
    """Files next to the configuration that hold keys or tokens."""
    named = [str(files.tokens), str(files.operator_token), str(files.directory / "container_key")]
    config = merged(files)
    auth = config.get("auth")
    if isinstance(auth, dict):
        named.append(str(auth.get("token_file") or ""))
    targets = config.get("targets")
    for target in targets.values() if isinstance(targets, dict) else []:
        if isinstance(target, dict):
            named += [str(target.get(k) or "") for k in ("client_key", "known_hosts")]
    return {(files.directory / Path(n).expanduser()).resolve() for n in named if n}


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _refusal(files: GatewayFiles, path: Path, secrets: set[Path]) -> str:
    root = files.directory.resolve()
    if not path.is_relative_to(root):
        return f"It is outside {files.directory}. Edit it where it is."
    held = {_identity(s) for s in secrets} - {None}
    if path.suffix != ".toml" or path in secrets or _identity(path) in held:
        return "It holds keys or tokens."
    if not path.is_file():
        return "There is no such file."
    return ""


def listing(files: GatewayFiles) -> list[ConfigFile]:
    """``config.toml`` and everything it includes, with the reason why one cannot be opened."""
    secrets = _secrets(files)
    root = files.directory.resolve()
    start = files.config.resolve()
    parsed = {path: data for path, _, data in _walk(files, {})}
    order = [start]
    for path in order:
        for _, child in _includes(parsed.get(path, {}), _folder(files, path)):
            if child not in order:
                order.append(child)
    out = []
    for path in order:
        inside = path.is_relative_to(root)
        targets = parsed.get(path, {}).get("targets")
        out.append(
            ConfigFile(
                name=str(path.relative_to(root)) if inside else str(path),
                path=path,
                reason=_refusal(files, path, secrets),
                targets=tuple(targets) if isinstance(targets, dict) else (),
            )
        )
    return out


def find(files: GatewayFiles, name: str) -> ConfigFile:
    """The editable file of that name. Raises ``NotEditable``."""
    entry = next((f for f in listing(files) if f.name == name), None)
    if entry is None:
        raise NotEditable("It is not a file of the gateway's configuration.")
    if entry.reason:
        raise NotEditable(entry.reason)
    return entry


def read(entry: ConfigFile) -> str:
    """The file's text. Raises ``NotEditable`` or ``OSError``."""
    fd = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotEditable("It is not a regular file.")
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise NotEditable("It is larger than 1 MiB.")
    if b"PRIVATE KEY-----" in raw:
        raise NotEditable("It holds keys or tokens.")
    try:
        return raw.decode().replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise NotEditable("It is not a text file.") from None


# ---------------------------------------------------------------------- what the editor shows

_HEADER = re.compile(r"^\s*\[")
_OWN_CLIENT = re.compile(
    rf"""^\s*\[\s*clients\s*\.\s*["']?{re.escape(clients.PREFIX)}[^\]]*\]\s*(?:#.*)?$"""
)
_STRING = r"\"\"\"(?:.|\n)*?\"\"\"|'''(?:.|\n)*?'''|\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'"
_SECRET = re.compile(
    rf"""(?P<key>(?<![\w-])(?:token_hash|token)["']?\s*=\s*)(?P<a>{_STRING})"""
    r"""|(?P<b>["']sha256:[0-9A-Fa-f]{16,}["'])"""
)
_HIDDEN = re.compile(r'"<hidden ([0-9a-f]{8})>"')


@dataclass(frozen=True)
class View:
    text: str
    # The blocks of the dashboard's own clients, and the strings behind the placeholders' ids.
    blocks: list[str] = field(default_factory=list)
    hidden: dict[str, str] = field(default_factory=dict)

    @property
    def hash(self) -> str:
        """Changes when the shown text does. A task's client that comes or goes is no change."""
        return hashlib.sha256(self.text.encode()).hexdigest()


def view(raw: str) -> View:
    """Raises ``NotEditable`` when a token could not be hidden."""
    shown: list[str] = []
    blocks: list[list[str]] = []
    inside = False
    for line in raw.split("\n"):
        if _OWN_CLIENT.match(line):
            inside = True
            blocks.append([line])
            if shown and not shown[-1].strip():
                shown.pop()
            continue
        if inside and _HEADER.match(line):
            inside = False
            _give_back(blocks[-1], shown)
        (blocks[-1] if inside else shown).append(line)
    if inside:
        _give_back(blocks[-1], shown)
    hidden: dict[str, str] = {}

    def hide(match: re.Match[str]) -> str:
        secret = match["a"] or match["b"]
        name = hashlib.sha256(secret.encode()).hexdigest()[:8]
        hidden[name] = secret
        return f'{match["key"] or ""}"<hidden {name}>"'

    text = _SECRET.sub(hide, "\n".join(shown).rstrip("\n") + "\n")
    listed = _parse(raw).get("clients")
    for client in listed.values() if isinstance(listed, dict) else []:
        for key in ("token", "token_hash"):
            value = client.get(key) if isinstance(client, dict) else None
            if value and str(value) in text:
                raise NotEditable(
                    "A client's token in it is written in a way the dashboard cannot hide."
                )
    return View(text, ["\n".join(b) for b in blocks], hidden)


def _give_back(block: list[str], shown: list[str]) -> None:
    """Blank lines and comments after a block are not the dashboard's."""
    end = len(block)
    while end > 1 and (not block[end - 1].strip() or block[end - 1].lstrip().startswith("#")):
        end -= 1
    shown += block[end:]
    del block[end:]


def restore(text: str, old: View) -> str:
    """The file for the edited ``text``: hidden values and the dashboard's clients are put
    back. Raises ``EditError`` when that is not possible or the text is no TOML."""
    text = text.replace("\r\n", "\n").rstrip("\n") + "\n"
    for match in _HIDDEN.finditer(text):
        if match[1] not in old.hidden:
            raise EditError(
                f"{match[0]} stands for no value of this file.",
                text.count("\n", 0, match.start()) + 1,
            )
    full = _HIDDEN.sub(lambda m: old.hidden[m[1]], text)
    data = parse(full)
    own = clients_of(data)
    if own:
        line = next(
            (i for i, line in enumerate(text.split("\n"), 1) if clients.PREFIX in line), None
        )
        raise EditError(
            f"The dashboard writes the clients named {clients.PREFIX}… itself. Open a bridge for "
            "the task instead.",
            line,
        )
    if old.blocks:
        full += "\n" + "\n\n".join(old.blocks) + "\n"
    before = {}
    for block in old.blocks:
        _merge(before, clients_of(_parse(block)))
    try:
        kept = clients_of(tomllib.loads(full)) == before
    except ValueError:
        kept = False
    if not kept:
        raise EditError(
            "The clients of the dashboard's tasks could not be put back. Write clients as "
            "[clients.<name>] tables."
        )
    return full


def clients_of(data: dict[str, Any]) -> dict[str, Any]:
    """The dashboard's own clients in a parsed file."""
    table = data.get("clients")
    return {
        k: v
        for k, v in (table.items() if isinstance(table, dict) else [])
        if k.startswith(clients.PREFIX)
    }


def parse(text: str) -> dict[str, Any]:
    """Raises ``EditError`` with the line of the mistake."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        message = str(exc)
        at = re.search(r"\s*\(at (?:line (\d+), column \d+|end of document)\)", message)
        line = None
        if at:
            line = int(at[1]) if at[1] else text.rstrip("\n").count("\n") + 1
            message = message[: at.start()]
        raise EditError(message, line) from None


# ---------------------------------------------------------------------- what a change means


def restart_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Changed settings a reload does not take over, as ``table.key``. Unknown tables count:
    a newer computeMCP may have more of them."""

    def flat(config: dict[str, Any]) -> dict[tuple[str, str], Any]:
        out = {}
        for table, values in config.items():
            if table in ("targets", "clients", "include"):
                continue
            for key, value in values.items() if isinstance(values, dict) else [("", values)]:
                out[(table, str(key))] = value
        return out

    old, new = flat(before), flat(after)
    return [
        f"{table}.{key}".rstrip(".")
        for table, key in sorted({*old, *new})
        if (table, key) not in LIVE and old.get((table, key)) != new.get((table, key))
    ]


def changed_units(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    """Machines and environments whose own settings differ. What a machine sets counts for its
    environments, which inherit it."""
    old, new = before.get("targets") or {}, after.get("targets") or {}
    out: set[str] = set()
    for name in {*old, *new}:
        a, b = (t.get(name) if isinstance(t.get(name), dict) else {} for t in (old, new))
        envs_a, envs_b = a.get("environments") or {}, b.get("environments") or {}
        whole = {**a, "environments": None} != {**b, "environments": None}
        if whole:
            out.add(name)
        out |= {
            f"{name}.{e}" for e in {*envs_a, *envs_b} if whole or envs_a.get(e) != envs_b.get(e)
        }
    return out


# Values the gateway runs, and where: on the machine, with the account it logs in with.
_COMMANDS = ("provision_command", "connect_command", "close_command")


def new_commands(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """New or changed values that run something, for the user to see before saving."""
    out = []
    old, new = before.get("targets") or {}, after.get("targets") or {}
    for name, target in new.items() if isinstance(new, dict) else []:
        if not isinstance(target, dict):
            continue
        was = old.get(name) if isinstance(old.get(name), dict) else {}
        for key in _COMMANDS:
            if target.get(key) and target[key] != was.get(key):
                out.append(f"{key} of {name} runs on {name}: {_words(target[key])}")
        bundle, had = target.get("bundle"), was.get("bundle")
        lines = bundle.get("provision-env") if isinstance(bundle, dict) else None
        known = had.get("provision-env") if isinstance(had, dict) else None
        for line in lines if isinstance(lines, list) else []:
            if line not in (known or []):
                out.append(f"provision-env of {name} runs on {name}: {line}")
    ssh, had = after.get("ssh"), before.get("ssh")
    config = ssh.get("config") if isinstance(ssh, dict) else None
    if config and config != (had.get("config") if isinstance(had, dict) else None):
        out.append(f"[ssh] config: {config} may start programs on this computer (ProxyCommand)")
    return out


def _words(value: Any) -> str:
    return " ".join(str(v) for v in value) if isinstance(value, list) else str(value)


def locate(text: str, message: str) -> int | None:
    """The line a message of the gateway's loader is about, as far as its words tell: the
    table it names, in it the key it names. None when it names none of this file."""
    best: tuple[int, int, int] | None = None  # length of the name, first and last line
    lines = text.split("\n")
    heads = [i for i, line in enumerate(lines) if _HEADER.match(line)]
    for n, start in enumerate(heads):
        name = re.sub(r"""[\s"'\[\]]""", "", lines[start].split("#", 1)[0])
        unit = name.replace(".environments.", ".")  # as the loader names an environment
        forms = {name, unit, unit.removeprefix("targets.")}
        hit = max(
            (len(f) for f in forms if re.search(rf"(?<![\w.-]){re.escape(f)}(?![\w-])", message)),
            default=0,
        )
        if hit and (best is None or hit > best[0]):
            best = (hit, start, heads[n + 1] if n + 1 < len(heads) else len(lines))
    if best is None:
        return None
    _, start, end = best
    for i in range(start + 1, end):
        key = slurm._line_key(lines[i])
        if key and re.search(rf"(?<![\w-]){re.escape(key)}(?![\w-])", message):
            return i + 1
    return start + 1


# ---------------------------------------------------------------------- the temporary copy


@contextlib.contextmanager
def staged(files: GatewayFiles, changed: dict[Path, str]) -> Iterator[Path]:
    """A copy of the configuration with ``changed`` in place of the files' own texts, readable
    by the user only and removed afterwards. Yields the copy's ``config.toml``."""
    root = files.directory.resolve()
    with tempfile.TemporaryDirectory(prefix="agentdash-compute-") as name:
        folder = Path(name).resolve()  # mode 0700

        def put(path: Path, text: str) -> None:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(text)

        def copy_of(path: Path) -> Path:
            if path == files.config.resolve():
                return folder / files.config.name
            return folder / path.relative_to(root) if path.is_relative_to(root) else path

        for path, text, data in _walk(files, changed):
            copy = copy_of(path)
            if not copy.is_relative_to(folder):
                continue  # read where it is
            for entry, child in _includes(data, _folder(files, path)):
                # An entry that would not lead to the copy of its file names it in full.
                if (copy.parent / entry).resolve() != copy_of(child):
                    for quote in ('"', "'"):
                        text = text.replace(f"{quote}{entry}{quote}", f'"{copy_of(child)}"')
            put(copy, text)
        with contextlib.suppress(OSError):
            put(folder / files.tokens.name, files.tokens.read_text())
        yield folder / files.config.name


# ---------------------------------------------------------------------- [sessions]


def set_sessions(raw: str, values: dict[str, int]) -> str:
    """``config.toml`` with ``[sessions]`` keys set, everything else as it was."""
    before = tomllib.loads(raw)
    lines = raw.rstrip("\n").split("\n")
    block = slurm._put(lines, "[sessions]", values, set(values))
    new = "\n".join([*lines, *(["", *block] if block else [])]) + "\n"
    expected = {**before, "sessions": {**(before.get("sessions") or {}), **values}}
    try:
        safe = tomllib.loads(new) == expected
    except ValueError:
        safe = False
    if not safe:
        raise ValueError("[sessions] could not be edited safely; change it in the file.")
    return new
