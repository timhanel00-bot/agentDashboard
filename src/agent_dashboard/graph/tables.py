MIGRATIONS = [
    """
    CREATE TABLE nodes (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        parent TEXT,
        data TEXT NOT NULL
    );
    CREATE TABLE channels (
        id TEXT PRIMARY KEY,
        data TEXT NOT NULL
    );
    CREATE TABLE edges (
        id TEXT PRIMARY KEY,
        channel TEXT NOT NULL,
        scope TEXT,
        data TEXT NOT NULL
    );
    """,
]

_CHANNEL = (
    "json_extract(data, '$.project') = :project AND json_extract(data, '$.peer_project') IS NULL"
)
BACKUP = {
    "nodes": ("graph", "json_extract(data, '$.project') = :project"),
    # Cross-project channels are dynamic and short-lived; their other end is elsewhere.
    "channels": ("graph", _CHANNEL),
    "edges": ("graph", f"channel IN (SELECT id FROM channels WHERE {_CHANNEL})"),
}
