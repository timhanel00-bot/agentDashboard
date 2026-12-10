from agent_dashboard.store.backup import PROJECT_NODES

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

BACKUP = {
    "transcript": (
        "messages",
        f"(agent IN {PROJECT_NODES} OR agent IN "
        f"(SELECT id FROM subagents WHERE agent IN {PROJECT_NODES}))",
    ),
}
