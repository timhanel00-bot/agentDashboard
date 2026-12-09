MIGRATIONS = [
    """
    CREATE TABLE transcript (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL,
        session_id TEXT,
        ts TEXT NOT NULL,
        kind TEXT NOT NULL,
        data TEXT NOT NULL
    );
    CREATE INDEX transcript_agent ON transcript(agent, seq);
    """,
]
