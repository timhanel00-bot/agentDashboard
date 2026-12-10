"""Replaces the stored rows of a project (or the dashboard-wide ones) by those of a backup."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from agent_dashboard.store import Store

Rows = Callable[[str], Iterable[dict[str, Any]]]


def replace_rows(store: Store, conditions: dict[str, str], project: str, rows: Rows) -> None:
    """For each table: delete the rows its condition selects, insert ``rows(table)``. Inserted
    rows that the condition does not select (they belong to something that is not there) go
    again. Runs inside the caller's transaction."""
    params = {"project": project}
    old = {table: _rowids(store, table, cond, params) for table, cond in conditions.items()}
    for table, ids in old.items():
        _delete(store, table, ids)

    # ``seq`` counts over the whole dashboard: where another project has the same numbers the
    # restored ones move behind the last, all by the same amount so that they keep matching
    # (``message_files.seq`` is the one of its message).
    loaded = {table: list(rows(table)) for table in conditions}
    shift = _shift(store, loaded)
    new: dict[str, list[int]] = {}
    for table, entries in loaded.items():
        columns = {row["name"] for row in store.query(f"PRAGMA table_info({table})")}
        new[table] = []
        for entry in entries:
            values = {k: v for k, v in entry.items() if k in columns}
            if shift and "seq" in values:
                values["seq"] += shift
            names = ", ".join(values)
            marks = ", ".join("?" * len(values))
            cursor = store.execute(
                f"INSERT INTO {table}({names}) VALUES({marks})",  # noqa: S608
                list(values.values()),
            )
            new[table].append(cursor.lastrowid or 0)
    stray = {}
    for table, cond in conditions.items():
        belongs = set(_rowids(store, table, cond, params))
        stray[table] = [rowid for rowid in new[table] if rowid not in belongs]
    for table, ids in stray.items():
        _delete(store, table, ids)


def _rowids(store: Store, table: str, cond: str, params: dict[str, str]) -> list[int]:
    rows = store.query(f"SELECT rowid AS r FROM {table} WHERE {cond}", params)  # noqa: S608
    return [row["r"] for row in rows]


def _delete(store: Store, table: str, ids: list[int]) -> None:
    store.executemany(f"DELETE FROM {table} WHERE rowid=?", [[i] for i in ids])  # noqa: S608


def _shift(store: Store, loaded: dict[str, list[dict[str, Any]]]) -> int:
    top, clash = 0, False
    for table, entries in loaded.items():
        numbers = [entry["seq"] for entry in entries if "seq" in entry]
        if not numbers:
            continue
        row = store.query_one(f"SELECT max(seq) AS top FROM {table}")  # noqa: S608
        top = max(top, (row["top"] if row else None) or 0)
        taken = store.query_one(
            f"SELECT 1 FROM {table} WHERE seq BETWEEN ? AND ? LIMIT 1",  # noqa: S608
            [min(numbers), max(numbers)],
        )
        clash = clash or taken is not None
    return top if clash else 0
