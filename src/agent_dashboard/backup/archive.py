"""The backup file: a ZIP (deflate, readable only by the user).

::

    manifest.json                          what is in it; written last, so a cut-off file has none
    general/tables/<table>.jsonl           dashboard-wide rows (``BACKUP_GENERAL``)
    general/skills.tar, presets.tar, bundles.tar
    projects/<id>/tables/<table>.jsonl     rows of one project (``BACKUP``)
    projects/<id>/sessions.jsonl           agent, session id and its CLI
    projects/<id>/attachments/<message>.tar
    projects/<id>/shares/<share>.tar       staged copies of shared files
    projects/<id>/uploads/<stage>.tar      staged copies of embedded files
    projects/<id>/workspaces/<agent>.tar
    projects/<id>/repos/<name>.tar         repository mirrors

Credentials are never part of it: the bridge's client files, API keys and the CLIs' sign-ins.
"""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO, Any

from pydantic import ValidationError

from agent_dashboard.backup import trees
from agent_dashboard.backup.trees import BadArchive
from agent_dashboard.domain.backups import Backup, BackupProject, BackupSections

FORMAT = "agentDashboard-backup"
VERSION = 1
ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# The bridge client's credentials in a workspace.
PRIVATE = frozenset({".terok-compute"})


class Writer:
    def __init__(self, out: IO[bytes], progress: trees.Progress) -> None:
        self.progress = progress
        self.unreadable: list[str] = []
        self.zip = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6)

    def lines(self, name: str, rows: Iterable[dict[str, Any]]) -> None:
        with self.zip.open(name, "w", force_zip64=True) as out:
            for row in rows:
                out.write(json.dumps(row, separators=(",", ":")).encode() + b"\n")

    def tree(self, name: str, folder: Path) -> None:
        """Store ``folder``, whose parent the host owns; nothing when it does not exist."""
        if not folder.is_dir() or folder.is_symlink():
            return
        with self.zip.open(name, "w", force_zip64=True) as out:
            skipped = trees.pack(folder.parent, folder.name, out, self.progress, PRIVATE)
        self.unreadable += [f"{name.removesuffix('.tar')}: {path}" for path in skipped]

    def finish(self, manifest: dict[str, Any]) -> None:
        data = {"format": FORMAT, "version": VERSION, **manifest}
        self.zip.writestr("manifest.json", json.dumps(data, indent=2))


class Reader:
    def __init__(self, path: Path, progress: trees.Progress = lambda _n: None) -> None:
        self.path, self.progress = path, progress
        try:
            self.zip = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise BadArchive(f"{path.name} is not a backup: {exc}") from exc
        try:
            self.info = self._info()
        except BaseException:
            self.zip.close()
            raise
        self.names = set(self.zip.namelist())

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.zip.close()

    def _info(self) -> Backup:
        try:
            data = json.loads(self.zip.read("manifest.json"))
            if data["format"] != FORMAT:
                raise ValueError("unknown format")
            if data["version"] > VERSION:
                raise BadArchive("this backup was made by a newer version of the dashboard")
            projects = [BackupProject.model_validate(p) for p in data["projects"]]
            if not all(ID.match(p.id) for p in projects):
                raise ValueError("invalid project id")
            return Backup(
                path=str(self.path),
                name=self.path.name,
                size=self.path.stat().st_size,
                created_at=data["created_at"],
                kind=data["kind"],
                automatic=bool(data.get("automatic")),
                sections=BackupSections.model_validate(data["sections"]),
                projects=projects,
            )
        except (KeyError, TypeError, ValueError, ValidationError, zipfile.BadZipFile) as exc:
            raise BadArchive(f"{self.path.name} is not a backup of the dashboard") from exc

    def lines(self, name: str) -> Iterator[dict[str, Any]]:
        if name not in self.names:
            return
        try:
            with self.zip.open(name) as source:
                for line in source:
                    yield json.loads(line)
        except (ValueError, zipfile.BadZipFile) as exc:
            raise BadArchive(f"the backup is damaged ({name})") from exc

    def trees(self, folder: str) -> list[tuple[str, str]]:
        """``(entry, name)`` of every ``<folder>/<name>.tar``."""
        found = []
        for entry in sorted(self.names):
            if entry.startswith(f"{folder}/") and entry.endswith(".tar"):
                found.append((entry, entry[len(folder) + 1 : -len(".tar")]))
        return found

    def unpack(self, entry: str, target: Path, keep: frozenset[str] = frozenset()) -> None:
        try:
            with self.zip.open(entry) as source:
                trees.unpack(source, target.parent, target.name, self.progress, keep)
        except zipfile.BadZipFile as exc:
            raise BadArchive(f"the backup is damaged ({entry})") from exc


def read_rows(
    db: sqlite3.Connection, table: str, condition: str, params: dict[str, Any]
) -> Iterator[dict[str, Any]]:
    cursor = db.execute(f"SELECT * FROM {table} WHERE {condition} ORDER BY rowid", params)  # noqa: S608
    names = [column[0] for column in cursor.description]
    for row in cursor:
        yield dict(zip(names, row, strict=True))
