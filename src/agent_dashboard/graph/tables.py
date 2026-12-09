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
