MIGRATIONS = [
    """
    CREATE TABLE shares (
        id TEXT PRIMARY KEY,
        level TEXT NOT NULL,
        target TEXT NOT NULL,
        project TEXT NOT NULL,
        created_at TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX shares_target ON shares(target);
    CREATE TABLE share_mounts (
        share TEXT NOT NULL,
        agent TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY (share, agent)
    );
    """,
]
