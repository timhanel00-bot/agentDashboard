"""The shared skill repository on disk (PLAN.md section 6.3).

Layout, the same as ``~/skripts/skills``::

    <root>/<name>/SKILL.md              frontmatter with ``name`` and ``description``
    <root>/<name>/references/...        optional
    <root>/<name>/scripts/...           optional
    <root>/<name>/agents/...            optional
    <root>/.history/<name>/<stamp>/     the skill as it was before the change at <stamp>
    <root>/.history/<name>/<stamp>/meta.json   {author, why, action, existed}

Every change (write, delete, revert, import) first snapshots the current version into
``.history`` (the newest ``MAX_REVISIONS`` per skill are kept), so the history is a list of
changes and reverting to a change restores the version that change replaced. A snapshot of a
skill that did not exist yet has ``existed: false``; reverting to it deletes the skill.

All paths given by callers are validated: a skill name is a lowercase slug and a file path is a
relative path inside one of the allowed top-level entries, so nothing can escape the skill's
own directory.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import yaml

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SUBDIRS = ("references", "scripts", "agents")
MAX_FILE_BYTES = 256 * 1024
MAX_SKILL_BYTES = 2 * 1024 * 1024
MAX_FILES = 200
HISTORY = ".history"
# Revisions kept per skill (finding 5: every write snapshots the whole skill).
MAX_REVISIONS = 50


class SkillError(ValueError):
    """Invalid skill name, path or layout. Message is meant for the user or agent."""


class SkillNotFound(LookupError):
    pass


# Soft limit on a skill's size (PLAN.md 11.3, Skill maintenance): words of the SKILL.md body.
SOFT_LIMIT_WORDS = 600


def body_words(text: str) -> int:
    """Words of a SKILL.md without its frontmatter (what an agent reads as instructions)."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), 0)
        lines = lines[end + 1 :]
    return len("\n".join(lines).split())


def _words_of(path: Path) -> int | None:
    try:
        return body_words(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


@dataclass
class SkillInfo:
    name: str
    description: str
    files: list[str]
    updated_at: str | None
    revisions: int
    # Words of the SKILL.md body.
    words: int = 0


@dataclass
class Revision:
    id: str
    created_at: str
    author: str
    why: str
    action: str
    existed: bool
    # Words of the SKILL.md body in the version this change replaced (None if none existed).
    words: int | None = None


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _stamp_iso(stamp: str) -> str:
    try:
        return (
            datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ")
            .replace(tzinfo=UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
    except ValueError:
        return stamp


def check_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise SkillError(
            f"invalid skill name {name!r}: use 1-64 lowercase letters, digits and '-', "
            "starting with a letter or digit"
        )
    return name


def check_rel_path(path: str) -> str:
    """Validate a file path relative to a skill directory; returns it normalised."""
    if not isinstance(path, str) or not path or "\\" in path or "\x00" in path:
        raise SkillError(f"invalid file path {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise SkillError(f"file path {path!r} must be relative and must not contain '.' or '..'")
    if any(part.startswith(".") for part in pure.parts):
        raise SkillError(f"file path {path!r}: hidden files are not allowed")
    if str(pure) == "SKILL.md":
        return "SKILL.md"
    if len(pure.parts) < 2 or pure.parts[0] not in SUBDIRS:
        raise SkillError(f"file path {path!r}: files go in SKILL.md or under {', '.join(SUBDIRS)}/")
    return str(pure)


def parse_frontmatter(text: str) -> dict:
    """Return the YAML frontmatter of a SKILL.md, or raise SkillError."""
    if not text.startswith("---"):
        raise SkillError("SKILL.md must start with a '---' frontmatter block")
    lines = text.splitlines()
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        raise SkillError("SKILL.md frontmatter is not closed by '---'") from None
    try:
        data = yaml.safe_load("\n".join(lines[1:end])) or {}
    except yaml.YAMLError as exc:
        raise SkillError(f"SKILL.md frontmatter is not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise SkillError("SKILL.md frontmatter must be a mapping")
    return data


def validate_skill_md(name: str, text: str) -> str:
    """Check the frontmatter; returns the description."""
    data = parse_frontmatter(text)
    if data.get("name") != name:
        raise SkillError(f"SKILL.md frontmatter 'name' must be {name!r}, got {data.get('name')!r}")
    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        raise SkillError("SKILL.md frontmatter needs a non-empty 'description'")
    if len(description) > 1024:
        raise SkillError("SKILL.md 'description' is longer than 1024 characters")
    return description.strip()


def validate_tree(name: str, files: dict[str, bytes]) -> str:
    """Validate a complete skill given as ``{relative path: content}``; returns description."""
    if "SKILL.md" not in files:
        raise SkillError("a skill needs a SKILL.md")
    if len(files) > MAX_FILES:
        raise SkillError(f"a skill may have at most {MAX_FILES} files")
    total = 0
    for path, content in files.items():
        check_rel_path(path)
        if len(content) > MAX_FILE_BYTES:
            raise SkillError(f"{path} is larger than {MAX_FILE_BYTES // 1024} KiB")
        total += len(content)
    if total > MAX_SKILL_BYTES:
        raise SkillError(f"the skill is larger than {MAX_SKILL_BYTES // 1024 // 1024} MiB")
    try:
        text = files["SKILL.md"].decode("utf-8")
    except UnicodeDecodeError:
        raise SkillError("SKILL.md must be UTF-8 text") from None
    return validate_skill_md(name, text)


def read_tree(directory: Path) -> dict[str, bytes]:
    """Read a skill directory into ``{relative path: bytes}``. Symlinks are refused."""
    files: dict[str, bytes] = {}
    root = directory.resolve()
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory).as_posix()
        parts = PurePosixPath(rel).parts
        if any(part.startswith(".") or part == "__pycache__" for part in parts):
            continue
        if path.is_symlink():
            raise SkillError(f"{rel} is a symlink; skills may not contain links")
        if path.is_dir():
            continue
        if not path.resolve().is_relative_to(root):
            raise SkillError(f"{rel} is outside the skill directory")
        files[rel] = path.read_bytes()
    return files


def write_tree(directory: Path, files: dict[str, bytes]) -> None:
    """Replace ``directory`` with exactly ``files`` (written next to it, then swapped in)."""
    tmp = directory.with_name(f".{directory.name}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    root = tmp.resolve()
    for rel, content in files.items():
        target = (tmp / check_rel_path(rel)).resolve()
        if not target.is_relative_to(root):
            raise SkillError(f"{rel} escapes the skill directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    old = directory.with_name(f".{directory.name}.old")
    if old.exists():
        shutil.rmtree(old)
    if directory.exists():
        directory.rename(old)
    tmp.rename(directory)
    if old.exists():
        shutil.rmtree(old)


class SkillStore:
    """File-backed skill repository with revisions. Thread-safe for one process."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ reading

    def _dir(self, name: str) -> Path:
        return self.root / check_name(name)

    def exists(self, name: str) -> bool:
        return (self._dir(name) / "SKILL.md").is_file()

    def names(self) -> list[str]:
        return sorted(
            p.name
            for p in self.root.iterdir()
            if p.is_dir() and NAME_RE.match(p.name) and (p / "SKILL.md").is_file()
        )

    def info(self, name: str) -> SkillInfo:
        directory = self._dir(name)
        if not (directory / "SKILL.md").is_file():
            raise SkillNotFound(f"unknown skill {name!r}")
        files = sorted(
            p.relative_to(directory).as_posix()
            for p in directory.rglob("*")
            if p.is_file() and not p.is_symlink()
        )
        try:
            description = validate_skill_md(name, (directory / "SKILL.md").read_text("utf-8"))
        except (SkillError, UnicodeDecodeError) as exc:
            description = f"(invalid SKILL.md: {exc})"
        revisions = self.history(name)
        return SkillInfo(
            name=name,
            description=description,
            files=files,
            updated_at=revisions[0].created_at if revisions else None,
            revisions=len(revisions),
            words=_words_of(directory / "SKILL.md") or 0,
        )

    def list(self) -> list[SkillInfo]:
        return [self.info(n) for n in self.names()]

    def read_file(self, name: str, path: str) -> str:
        rel = check_rel_path(path)
        directory = self._dir(name)
        if not directory.is_dir():
            raise SkillNotFound(f"unknown skill {name!r}")
        target = (directory / rel).resolve()
        if not target.is_relative_to(directory.resolve()) or not target.is_file():
            raise SkillNotFound(f"skill {name!r} has no file {rel}")
        try:
            return target.read_text("utf-8")
        except UnicodeDecodeError:
            raise SkillError(f"{rel} is not a text file") from None

    def files(self, name: str) -> dict[str, bytes]:
        directory = self._dir(name)
        if not directory.is_dir():
            raise SkillNotFound(f"unknown skill {name!r}")
        return read_tree(directory)

    def signature(self, name: str) -> str:
        """Changes whenever the skill's content changes (used by sync)."""
        directory = self._dir(name)
        parts = []
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                st = path.stat()
                parts.append(f"{path.relative_to(directory)}:{st.st_size}:{st.st_mtime_ns}")
        return "|".join(parts)

    def history(self, name: str) -> list[Revision]:
        base = self.root / HISTORY / check_name(name)
        if not base.is_dir():
            return []
        result = []
        for entry in sorted(base.iterdir(), reverse=True):
            meta_path = entry / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            result.append(
                Revision(
                    id=entry.name,
                    created_at=_stamp_iso(entry.name),
                    author=str(meta.get("author", "?")),
                    why=str(meta.get("why", "")),
                    action=str(meta.get("action", "write")),
                    existed=bool(meta.get("existed", True)),
                    words=_words_of(entry / "skill" / "SKILL.md"),
                )
            )
        return result

    def revision_files(self, name: str, revision: str) -> dict[str, bytes]:
        directory = self._revision_dir(name, revision)
        return read_tree(directory / "skill") if (directory / "skill").is_dir() else {}

    def _revision_dir(self, name: str, revision: str) -> Path:
        if not re.fullmatch(r"\d{8}T\d{12}Z(-\d+)?", revision or ""):
            raise SkillError(f"invalid revision id {revision!r}")
        directory = self.root / HISTORY / check_name(name) / revision
        if not (directory / "meta.json").is_file():
            raise SkillNotFound(f"skill {name!r} has no revision {revision}")
        return directory

    # ------------------------------------------------------------------ writing

    def _snapshot(self, name: str, author: str, why: str, action: str) -> str:
        base = self.root / HISTORY / name
        base.mkdir(parents=True, exist_ok=True)
        stamp = _stamp()
        n = 1
        while (base / stamp).exists():
            stamp = f"{_stamp()}-{n}"
            n += 1
        target = base / stamp
        target.mkdir()
        directory = self._dir(name)
        existed = directory.is_dir()
        if existed:
            shutil.copytree(directory, target / "skill", symlinks=True)
        meta = {"author": author, "why": why, "action": action, "existed": existed}
        (target / "meta.json").write_text(json.dumps(meta, indent=2))
        for old in sorted(p for p in base.iterdir() if p.is_dir())[:-MAX_REVISIONS]:
            shutil.rmtree(old, ignore_errors=True)
        return stamp

    def put(
        self, name: str, files: dict[str, bytes], author: str, why: str = "", action: str = "write"
    ) -> SkillInfo:
        """Replace the skill with exactly ``files`` (validated), recording a revision."""
        check_name(name)
        validate_tree(name, files)
        with self._lock:
            directory = self._dir(name)
            if directory.is_dir() and read_tree(directory) == files:
                return self.info(name)
            self._snapshot(name, author, why, action)
            write_tree(directory, files)
        return self.info(name)

    def update(
        self,
        name: str,
        changes: dict[str, str | bytes],
        delete: list[str] | None = None,
        author: str = "user",
        why: str = "",
    ) -> SkillInfo:
        """Change some files of a skill (or create it); other files stay."""
        check_name(name)
        with self._lock:
            directory = self._dir(name)
            files = read_tree(directory) if directory.is_dir() else {}
            for path in delete or []:
                rel = check_rel_path(path)
                if rel == "SKILL.md":
                    raise SkillError("SKILL.md cannot be deleted; delete the skill instead")
                if rel not in files:
                    raise SkillError(f"skill {name!r} has no file {rel} to delete")
                del files[rel]
            for path, content in changes.items():
                rel = check_rel_path(path)
                files[rel] = content.encode("utf-8") if isinstance(content, str) else content
            action = "write" if directory.is_dir() else "create"
            return self.put(name, files, author, why, action)

    def delete(self, name: str, author: str = "user", why: str = "") -> None:
        with self._lock:
            directory = self._dir(name)
            if not directory.is_dir():
                raise SkillNotFound(f"unknown skill {name!r}")
            self._snapshot(name, author, why, "delete")
            shutil.rmtree(directory)

    def revert(self, name: str, revision: str, author: str = "user", why: str = "") -> bool:
        """Restore the version saved at ``revision``. Returns False if that deleted the skill."""
        with self._lock:
            directory = self._revision_dir(name, revision)
            meta = json.loads((directory / "meta.json").read_text())
            why = why or f"revert to the version before {revision}"
            if not meta.get("existed", True) or not (directory / "skill").is_dir():
                if self._dir(name).is_dir():
                    self.delete(name, author, why)
                return False
            self.put(name, read_tree(directory / "skill"), author, why, "revert")
            return True

    def import_dir(
        self, source: Path, author: str = "user", overwrite: bool = False
    ) -> tuple[str, str]:
        """Import one skill directory. Returns (name, outcome) with outcome
        ``imported``, ``updated``, ``unchanged`` or ``exists``."""
        if source.is_symlink() or not source.is_dir():
            raise SkillError(f"{source} is not a directory")
        name = check_name(source.name)
        files = read_tree(source)
        validate_tree(name, files)
        with self._lock:
            if self.exists(name):
                if read_tree(self._dir(name)) == files:
                    return name, "unchanged"
                if not overwrite:
                    return name, "exists"
                self.put(name, files, author, f"import from {source}", "import")
                return name, "updated"
            self.put(name, files, author, f"import from {source}", "import")
            return name, "imported"
