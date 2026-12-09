"""SQLite store shared by all packages.

Each package declares its own tables in its own ``tables.py``::

    # src/agent_dashboard/<pkg>/tables.py
    MIGRATIONS = [
        "CREATE TABLE things (id TEXT PRIMARY KEY, data TEXT NOT NULL)",
        "ALTER TABLE things ADD COLUMN created_at TEXT",   # appended later, never edited
    ]

``Store.migrate`` discovers every ``agent_dashboard.**.tables`` module and applies the entries
not yet applied, tracked per module in ``schema_migrations``. Never edit or reorder an applied
entry; append a new one.
"""

from agent_dashboard.store.db import Store, discover_migrations, dumps, new_id

__all__ = ["Store", "discover_migrations", "dumps", "new_id"]
