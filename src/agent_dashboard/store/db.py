from __future__ import annotations

import importlib
import json
import logging
import pkgutil
import secrets
import sqlite3
import string
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import agent_dashboard

log = logging.getLogger(__name__)
_ALPHABET = string.ascii_lowercase + string.digits


def new_id(length: int = 10) -> str:
    """Short random id used for every domain object."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def discover_migrations() -> dict[str, list[str]]:
    """Map ``<module>`` -> MIGRATIONS for every ``agent_dashboard.**.tables`` module."""
    found: dict[str, list[str]] = {}
    for info in pkgutil.walk_packages(
        agent_dashboard.__path__, "agent_dashboard.", onerror=lambda name: None
    ):
        if info.name.rsplit(".", 1)[-1] != "tables":
            continue
        try:
            module = importlib.import_module(info.name)
        except Exception:
            log.exception("tables module %s failed to import; skipped", info.name)
            continue
        migrations = getattr(module, "MIGRATIONS", None)
        if migrations:
            found[info.name.removeprefix("agent_dashboard.")] = list(migrations)
    return dict(sorted(found.items()))


class Store:
    """One SQLite connection guarded by a lock.

    Calls are short and synchronous; that is fine for a single-user localhost app. Use
    ``with store.tx() as db:`` for several statements that must commit together.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._lock = threading.RLock()
        self._depth = 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self) -> Iterator[Store]:
        """Transaction; nested calls join the outer transaction."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if outer:
                    self._conn.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                self._conn.execute("COMMIT")

    def execute(self, sql: str, params: Sequence[Any] | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Sequence[Any] | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def migrate(self, migrations: dict[str, list[str]] | None = None) -> None:
        if migrations is None:
            migrations = discover_migrations()
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " module TEXT PRIMARY KEY, applied INTEGER NOT NULL)"
            )
            for module, steps in migrations.items():
                row = self.query_one(
                    "SELECT applied FROM schema_migrations WHERE module=?", [module]
                )
                applied = row["applied"] if row else 0
                for index in range(applied, len(steps)):
                    with self.tx():
                        for statement in _split(steps[index]):
                            self._conn.execute(statement)
                        self._conn.execute(
                            "INSERT INTO schema_migrations(module, applied) VALUES(?, ?)"
                            " ON CONFLICT(module) DO UPDATE SET applied=excluded.applied",
                            [module, index + 1],
                        )


def _split(script: str) -> list[str]:
    """Split a migration entry into statements (entries may hold several, ``;``-separated)."""
    statements, buffer = [], ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)
